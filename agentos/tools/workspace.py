"""Рабочая папка задачи: все файловые инструменты видят только её."""

from __future__ import annotations

from pathlib import Path

from .base import ToolError

IGNORED_DIRS = {
    ".git", "__pycache__", "node_modules", ".venv", "venv", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", "dist", "build", ".idea", ".vscode",
}


def is_ignored_dir(name: str) -> bool:
    return name in IGNORED_DIRS or name.endswith(".egg-info")


class Workspace:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def resolve(self, rel: str, *, writable: bool = False) -> Path:
        """Путь внутри рабочей папки. Выход наружу (.., абсолютный путь, симлинк) запрещён."""
        if not rel or not rel.strip():
            raise ToolError("Путь не задан.")
        p = (self.root / rel).resolve()  # resolve раскрывает и симлинки
        if p != self.root and self.root not in p.parents:
            raise ToolError(f"Путь '{rel}' выходит за пределы рабочей папки. Используйте путь внутри проекта.")
        if writable and ".git" in p.relative_to(self.root).parts:
            raise ToolError("Папка .git служебная, менять её нельзя.")
        return p

    def rel(self, p: Path) -> str:
        r = p.resolve().relative_to(self.root)
        return str(r) if str(r) != "." else "."
