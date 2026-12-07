"""Собрать docs/MODULE_INDEX.md: одна строка на модуль пакета agentos."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "agentos"
INDEX = ROOT / "docs" / "MODULE_INDEX.md"
HEADER = """# Индекс модулей agentos

Генерируется `scripts/build_module_index.py`, не редактируйте руками —
повторный запуск скрипта перезапишет файл. Одна строка на модуль: путь,
назначение (первая строка docstring модуля) и ключевые публичные имена
(классы, функции, константы верхнего уровня, без `_`-префикса).

`agentos/scripts_data/` не входит в индекс: это не модули пакета, а
`.py`-тексты, которые читаются как данные и исполняются внутри Blender/
Docker-песочницы (см. `agentos/resources.py`).

| Модуль | Назначение | Ключевые имена |
|---|---|---|
"""
MAX_NAMES = 10


EXCLUDED_DIRS = {"scripts_data", "static", "__pycache__"}


def discover() -> list[Path]:
    files = [
        p for p in PACKAGE.rglob("*.py")
        if not EXCLUDED_DIRS & set(p.relative_to(PACKAGE).parts[:-1])
    ]
    return sorted(files, key=lambda p: p.relative_to(ROOT).as_posix())


def public_names(tree: ast.Module) -> list[str]:
    names = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if not node.name.startswith("_"):
                names.append(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id.isupper():
                    names.append(target.id)
    return names[:MAX_NAMES]


def purpose(tree: ast.Module, path: Path) -> str:
    doc = ast.get_docstring(tree)
    if not doc:
        raise ValueError(f"{path}: нет docstring модуля — добавьте однострочный, не оставляйте индекс с заглушкой")
    return doc.strip().splitlines()[0].strip()


def build_rows() -> list[str]:
    rows = []
    for path in discover():
        relative = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
        row_purpose = purpose(tree, path).replace("|", "\\|")
        names = ", ".join(public_names(tree)) or "—"
        rows.append(f"| `{relative}` | {row_purpose} | {names} |")
    return rows


def render() -> str:
    return HEADER + "\n".join(build_rows()) + "\n"


def main() -> int:
    content = render()
    if "--check" in sys.argv:
        current = INDEX.read_text(encoding="utf-8") if INDEX.is_file() else ""
        if current != content:
            print("docs/MODULE_INDEX.md устарел. Запустите scripts/build_module_index.py")
            return 1
        return 0
    INDEX.write_text(content, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
