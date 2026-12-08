"""Правила зависимостей между подпакетами agentos (P3).

Проверка статическая, по AST, и видит импорты на любой глубине: внутри функций,
`try`, `if TYPE_CHECKING`. Это важно — нарушения в `core/perf.py` и `core/doctor.py`
прятались именно в ленивых импортах внутри функций и не находились поиском по
началу строки.

Разрешённое исключение одно и перечислено в `KNOWN`: `core/config.py` зависит от
`studios/scene/neural_config.py`. Оно задокументировано в `docs/PROJECT_MAP.md`
как находка P3, требующая отдельного решения. Новые исключения в этот список не
добавляются без решения владельца: правило нужно не для красоты, а чтобы базовый
слой оставался пригодным для импорта без панели, агента и студий.
"""

from __future__ import annotations

import ast

from agentos.resources import PACKAGE_DIR

# Кто какие подпакеты импортировать не должен.
FORBIDDEN = {
    "agentos.core": ("agentos.studios", "agentos.agent", "agentos.panel"),
    "agentos.studios": ("agentos.panel",),
}
KNOWN = {("agentos/core/config.py", "agentos.studios.scene.neural_config")}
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
    """Нарушений правил зависимостей, кроме известного исключения, нет."""
    extra = _violations() - KNOWN
    assert not extra, "новые нарушения правил зависимостей: " + "; ".join(
        f"{where} → {what}" for where, what in sorted(extra))


def test_known_exception_still_exists():
    """Известное исключение не исчезло молча: когда его уберут, список надо почистить."""
    stale = KNOWN - _violations()
    assert not stale, "исключение больше не нужно, уберите его из KNOWN: " + "; ".join(
        f"{where} → {what}" for where, what in sorted(stale))
