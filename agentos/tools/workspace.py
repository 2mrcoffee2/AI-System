"""Рабочая папка задачи: файловые инструменты не выходят за её границы."""

from __future__ import annotations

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
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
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
                raise ToolError("Доступ к секретам запрещён.")
        p = (self.root / rel).resolve()
        if p != self.root and self.root not in p.parents:
            raise ToolError(f"Путь {rel} выходит за пределы рабочей папки.")
        return p

    def rel(self, p: Path) -> str:
        r = p.resolve().relative_to(self.root)
        return r.as_posix() if str(r) != "." else "."

    def assert_no_secrets(self) -> None:
        """Не монтировать в песочницу рабочую папку с секретными env-файлами."""
        for path in self.root.rglob("*"):
            name = path.name.casefold()
            if name == ".env" or name.startswith(".env.") and name not in PUBLIC_ENV_TEMPLATES:
                raise ToolError(f"Секретный файл {path.relative_to(self.root)} находится в рабочей папке.")
