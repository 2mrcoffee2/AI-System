"""Рабочая папка задачи: файловые инструменты не выходят за её границы."""

from __future__ import annotations

import os
from pathlib import Path, PureWindowsPath

from .base import ToolError

IGNORED_DIRS = {
    ".git", "__pycache__", "node_modules", ".venv", "venv", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", "dist", "build", ".idea", ".vscode",
}
PUBLIC_ENV_TEMPLATES = frozenset({".env.example", ".env.sample", ".env.template"})


def is_ignored_dir(name: str) -> bool:
    return name in IGNORED_DIRS or name.endswith(".egg-info")


class Workspace:
    def __init__(self, root: str | Path, *, create: bool = True):
        self.root = Path(root).resolve()
        if create:
            self.root.mkdir(parents=True, exist_ok=True)

    def resolve(self, rel: str, *, writable: bool = False) -> Path:
        """Отклонить абсолютные пути, переходы вверх, симлинки и секреты."""
        if not rel or not rel.strip():
            raise ToolError("Путь не задан.")
        raw = Path(rel)
        if raw.is_absolute() or PureWindowsPath(rel).drive or chr(46) * 2 in raw.parts or chr(92) in rel:
            raise ToolError("Выход за пределы рабочей папки запрещён: нужен относительный путь без .. и обратных разделителей.")
        current = self.root
        for part in raw.parts:
            current = current / part
            if current.is_symlink():
                raise ToolError("Символические ссылки запрещены: возможен выход за пределы рабочей папки.")
            name = part.casefold()
            if name == ".git":
                raise ToolError("Это служебная область: доступ к метаданным запрещён.")
            if name == ".env" or (name.startswith(".env.") and name not in PUBLIC_ENV_TEMPLATES):
                raise ToolError("Доступ к секретам запрещён. Для шаблона используйте config.example.yaml или .env.example.")
        p = (self.root / rel).resolve()
        if p != self.root and self.root not in p.parents:
            raise ToolError(f"Путь {rel} выходит за пределы рабочей папки.")
        return p

    def rel(self, p: Path) -> str:
        r = p.resolve().relative_to(self.root)
        return r.as_posix() if str(r) != "." else "."

    def open_file(self, rel: str, mode: str = "r", *, create_parents: bool = False):
        """Открыть файл относительно закреплённого каталога без перехода по symlink."""
        path = self.resolve(rel, writable=mode != "r")
        if mode not in {"r", "w", "rb", "wb", "xb"}:
            raise ValueError("Неподдерживаемый режим открытия файла")
        if os.name == "nt":
            if create_parents:
                path.parent.mkdir(parents=True, exist_ok=True)
            return path.open(mode, encoding=None if "b" in mode else "utf-8")
        directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            parts = Path(rel).parts
            for part in parts[:-1]:
                try:
                    child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                    dir_fd=directory)
                except FileNotFoundError:
                    if not create_parents:
                        raise
                    os.mkdir(part, dir_fd=directory)
                    child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                    dir_fd=directory)
                os.close(directory)
                directory = child
            flags = os.O_RDONLY
            if not mode.startswith("r"):
                flags = os.O_WRONLY | os.O_CREAT | (os.O_EXCL if mode == "xb" else os.O_TRUNC)
            descriptor = os.open(parts[-1], flags | os.O_NOFOLLOW, 0o600, dir_fd=directory)
            return os.fdopen(descriptor, mode, encoding=None if "b" in mode else "utf-8")
        except OSError as error:
            raise ToolError(f"Безопасное открытие файла {rel} не удалось: {error.strerror}") from error
        finally:
            os.close(directory)

    def scan_dir(self, rel: str) -> list[tuple[str, bool, int]]:
        """Получить записи каталога, не следуя symlink после проверки пути."""
        path = self.resolve(rel)
        if os.name == "nt":
            return [(entry.name, entry.is_dir(), entry.lstat().st_size)
                    for entry in path.iterdir() if not entry.is_symlink()]
        descriptor = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in Path(rel).parts:
                if part == ".":
                    continue
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                dir_fd=descriptor)
                os.close(descriptor)
                descriptor = child
            with os.scandir(descriptor) as entries:
                return [(entry.name, entry.is_dir(follow_symlinks=False),
                         entry.stat(follow_symlinks=False).st_size)
                        for entry in entries if not entry.is_symlink()]
        except OSError as error:
            raise ToolError(f"Безопасный обход каталога {rel} не удался: {error.strerror}") from error
        finally:
            os.close(descriptor)

    def assert_no_secrets(self, *, reject_git: bool = False) -> None:
        """Не монтировать в песочницу рабочую папку с секретными env-файлами."""
        for path in self.root.rglob("*"):
            name = path.name.casefold()
            if reject_git and name == ".git":
                raise ToolError("Для запуска команды без доступа к .git используйте mirror-проект.")
            if name == ".env" or name.startswith(".env.") and name not in PUBLIC_ENV_TEMPLATES:
                raise ToolError(f"Секретный файл {path.relative_to(self.root)} находится в рабочей папке.")
