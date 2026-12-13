"""Правила зависимостей между подпакетами agentos (P3).

Проверка статическая, по AST, и видит импорты на любой глубине: внутри функций,
`try`, `if TYPE_CHECKING`. Это важно — нарушения в `core/perf.py` и `core/doctor.py`
прятались именно в ленивых импортах внутри функций и не находились поиском по
началу строки.

Исключений нет: последнее (`core/config.py` → `studios/scene/neural_config.py`)
закрыто в P6 переносом схемы конфигурации в `core/neural_config.py`. Новые
исключения не заводятся без решения владельца — правило нужно не для красоты, а
чтобы базовый слой оставался пригодным для импорта без панели, агента и студий.
Это же проверяется и на запуске: `core.config` импортируется, не затягивая
верхние слои.
"""

from __future__ import annotations

import ast
import subprocess
import sys

from agentos.resources import PACKAGE_DIR

# Кто какие подпакеты импортировать не должен.
FORBIDDEN = {
    "agentos.core": ("agentos.studios", "agentos.agent", "agentos.panel"),
    "agentos.studios": ("agentos.panel",),
}
SKIP_DIRS = {"scripts_data", "static", "__pycache__"}


def _module_package(path) -> tuple[str, ...]:
    """Пакет, в котором лежит модуль: agentos/core/perf.py → ('agentos', 'core')."""
    return ("agentos", *path.relative_to(PACKAGE_DIR).parts[:-1])


def _targets(tree: ast.Module, package: tuple[str, ...]):
    """Абсолютные имена модулей agentos, которые импортирует этот файл."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("agentos"):
                    yield alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                if node.module and node.module.startswith("agentos"):
                    yield node.module
                continue
            base = package[: len(package) - node.level + 1]
            yield ".".join((*base, node.module)) if node.module else ".".join(base)


def _violations() -> set[tuple[str, str]]:
    found = set()
    for path in sorted(PACKAGE_DIR.rglob("*.py")):
        parts = path.relative_to(PACKAGE_DIR).parts
        if SKIP_DIRS & set(parts[:-1]):
            continue
        package = _module_package(path)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for owner, forbidden in FORBIDDEN.items():
            if ".".join(package) != owner and not ".".join(package).startswith(owner + "."):
                continue
            for target in _targets(tree, package):
                if target.startswith(tuple(f"{name}." for name in forbidden)) or target in forbidden:
                    found.add((f"agentos/{'/'.join(parts)}", target))
    return found


def test_layer_rules_hold():
    """Нарушений правил зависимостей нет: исключений в списке больше не осталось."""
    found = _violations()
    assert not found, "нарушения правил зависимостей: " + "; ".join(
        f"{where} → {what}" for where, what in sorted(found))


def test_core_config_imports_without_upper_layers():
    """Загрузка конфигурации не затягивает студии, агента и панель.

    Статическая проверка видит только сам файл; этот тест подтверждает правило
    на запуске, в отдельном процессе, по фактическому составу sys.modules.
    """
    code = ("import sys, agentos.core.config;"
            "print(sorted(n for n in sys.modules"
            " if n.startswith(('agentos.studios', 'agentos.agent', 'agentos.panel'))))")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                            check=True, cwd=PACKAGE_DIR.parent)
    assert result.stdout.strip() == "[]", "core.config затянул верхние слои: " + result.stdout.strip()
