"""Инвариант P2: путь к скриптам-данным знает только `agentos/resources.py`.

Проверка статическая, по AST. Закрывает два случая сразу:

1. Ни один модуль пакета, кроме `resources.py`, не строит путь внутрь
   `scripts_data/` — чтение идёт через `read_script()`/`SCRIPTS_DIR`.
2. Если модуль всё же ссылается на соседний `.py` (`Path(__file__).with_name`
   или `.parent / "..."`), этот файл обязан существовать рядом. Такая ссылка
   законна только для настоящего модуля-соседа; у `video_pipeline.py` это
   `video_worker.py`, который импортируется как модуль, а не читается как
   скрипт-данные. Именно этот случай сломался при переупаковке P3
   (`PACKAGE_DIR / "video_worker.py"` указывал в несуществующий путь), и
   формулировка P2 «вне resources.py нет with_name» его не отличала от чтения
   скриптов-данных, хотя запрет был про второе.
"""

from __future__ import annotations

import ast

from agentos.resources import PACKAGE_DIR, SCRIPTS_DIR

SKIP_DIRS = {"scripts_data", "static", "__pycache__"}


def modules():
    for path in sorted(PACKAGE_DIR.rglob("*.py")):
        parts = path.relative_to(PACKAGE_DIR).parts
        if SKIP_DIRS & set(parts[:-1]) or path.name == "resources.py":
            continue
        source = path.read_text(encoding="utf-8")
        yield path, ast.parse(source), source


def module_relative(node: ast.AST, source: str) -> bool:
    """Путь строится от самого модуля, а не от рабочей папки задачи."""
    segment = ast.get_source_segment(source, node) or ""
    return "__file__" in segment or "PACKAGE_DIR" in segment


def docstrings(tree: ast.Module) -> set[int]:
    """id() строк-докстрингов: они описывают устройство и упоминать пути вправе."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) \
                    and isinstance(first.value.value, str):
                found.add(id(first.value))
    return found


def test_only_resources_knows_where_scripts_data_lives():
    """Путь к каталогу скриптов-данных не собирается нигде, кроме resources.py."""
    offenders = []
    for path, tree, _ in modules():
        allowed = docstrings(tree)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                    and "scripts_data" in node.value and id(node) not in allowed):
                offenders.append(f"{path.relative_to(PACKAGE_DIR).as_posix()}:{node.lineno}")
    assert not offenders, ("путь к scripts_data собирается вне resources.py: "
                           + ", ".join(offenders) + " — читайте через read_script()")


def test_every_sibling_python_file_reference_points_at_a_real_module():
    """Ссылка на соседний .py обязана указывать на существующий файл, не на скрипт-данные."""
    missing, as_data = [], []
    for path, tree, source in modules():
        for node in ast.walk(tree):
            name = None
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "with_name" and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and module_relative(node.func.value, source)):
                name = node.args[0].value
            elif (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div)
                  and isinstance(node.right, ast.Constant) and isinstance(node.right.value, str)
                  and module_relative(node.left, source)):
                name = node.right.value
            if not isinstance(name, str) or not name.endswith(".py"):
                continue
            where = f"{path.relative_to(PACKAGE_DIR).as_posix()}:{node.lineno}"
            if not (path.parent / name).is_file():
                missing.append(f"{where} -> {name}")
            if (SCRIPTS_DIR / name).is_file():
                as_data.append(f"{where} -> {name}")
    assert not missing, "ссылка на несуществующий соседний файл: " + ", ".join(missing)
    assert not as_data, ("скрипт-данные читается как сосед, а не через read_script(): "
                         + ", ".join(as_data))
