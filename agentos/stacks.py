"""Единый реестр стеков: образ, проверка, шаблон проекта и рецепт.

Других списков стеков в коде быть не должно: панель, CLI, шаблоны проектов,
выбор образа и проверка задачи берут сведения только отсюда.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

PYTEST_VERIFY = "python -m pytest -q -p no:cacheprovider"
DOTNET_IMAGE = "agentos-sandbox:dotnet"
# Проверка сети без Python: в образе .NET его нет, а bash есть во всех образах.
NETWORK_PROBE = "timeout 3 bash -c '</dev/tcp/1.1.1.1/53'"


class UnknownStack(ValueError):
    """Стек отсутствует в реестре."""


class StackNotImplemented(ValueError):
    """Стек объявлен, но ещё не поддерживается."""


@dataclass(frozen=True)
class Stack:
    name: str
    title: str
    image: str | None = None          # None: sandbox.image из конфига (Python)
    dockerfile: str = "Dockerfile"
    verify: str = PYTEST_VERIFY       # команда проверки «auto»
    extensions: tuple[str, ...] = ()
    template: str | None = None       # имя шаблона для `project add --template`
    recipe: str | None = None         # файл в skills/
    keywords: tuple[str, ...] = ()    # слова в описании задачи, выбирающие стек
    implemented: bool = True
    selectable: bool = True           # показывать в выборе стека панели
    tests: str = "pytest"             # pytest | dotnet | none: как считать тесты
    review: str = "python"            # python | none: проверки Critic поверх verify
    recipe_in_prompt: bool = False    # добавлять рецепт в системный запрос задачи
    check: str | None = None          # команда `agentos sandbox check` для образа стека
    static_check: str | None = None   # статические правила поверх verify (unity)
    note: str = ""

    def image_or(self, default_image: str) -> str:
        return self.image or default_image


# Порядок важен для выбора по тексту: более узкие стеки раньше.
_REGISTRY = (
    Stack("3d", "3D (Blender, OpenSCAD)", image="agentos-sandbox:3d", dockerfile="Dockerfile.3d",
          keywords=("3d", "blender", "openscad", "cadquery"), selectable=False,
          note="Используется разделом «3D», а не кодовыми задачами."),
    Stack("node", "Node.js", image="agentos-sandbox:node", dockerfile="Dockerfile.node",
          extensions=(".js", ".mjs", ".cjs", ".ts"), template="node", recipe="node-typescript.md",
          keywords=("node", "javascript", "typescript", "react", "express")),
    Stack("build-tools", "C/C++, Rust (build-tools)", image="agentos-sandbox:build-tools",
          dockerfile="Dockerfile.build-tools", extensions=(".c", ".h", ".rs"),
          keywords=("c++", "c/c++", "cmake", "rust", "build-tools")),
    Stack("unity", "Unity (C#)", image=DOTNET_IMAGE, dockerfile="Dockerfile.dotnet",
          verify="agentos-unity-check", extensions=(".cs", ".asmdef"), template="unity",
          recipe="unity-csharp.md", keywords=("unity", "monobehaviour"), tests="none", review="none",
          recipe_in_prompt=True, check="agentos-unity-check /opt/agentos/unity/sample", static_check="unity",
          note="Компиляция netstandard2.1, C# 9; Unity Editor не запускается, поведение игры не проверяется."),
    Stack("csharp", "C# (.NET)", image=DOTNET_IMAGE, dockerfile="Dockerfile.dotnet",
          verify="agentos-dotnet test", extensions=(".cs", ".csproj", ".sln"), template="csharp",
          recipe="csharp-dotnet.md", keywords=("c#", "csharp", ".net", "dotnet", "xunit"),
          tests="dotnet", review="none", recipe_in_prompt=True,
          check="dotnet --version && agentos-dotnet selftest"),
    Stack("cpp", "C++", implemented=False, selectable=False, extensions=(".cpp", ".hpp"),
          note="Каркас: отдельный стек C++ запланирован позже, сейчас C++ идёт через build-tools."),
    Stack("python", "Python", extensions=(".py",), template="python", recipe="pytest-project.md"),
)
STACKS: dict[str, Stack] = {stack.name: stack for stack in _REGISTRY}
DEFAULT = "python"


def get(name: str) -> Stack:
    """Вернуть стек по имени или понятную ошибку со списком доступных."""
    stack = STACKS.get(name)
    if stack is None:
        known = ", ".join(item.name for item in panel_stacks())
        raise UnknownStack(f"Неизвестный стек «{name}». Доступны: {known}")
    return stack


def require(name: str) -> Stack:
    """Стек для кодовой задачи: существует, реализован и доступен для выбора."""
    stack = get(name)
    if not stack.implemented:
        raise StackNotImplemented(f"Стек «{stack.title}» пока не реализован. {stack.note}".strip())
    if not stack.selectable:
        raise UnknownStack(f"Стек «{stack.title}» не используется для кодовых задач. {stack.note}".strip())
    return stack


def panel_stacks() -> list[Stack]:
    """Стеки, которые человек может выбрать для кодовой задачи."""
    return [stack for stack in _REGISTRY if stack.selectable and stack.implemented]


def for_text(text: str) -> Stack:
    """Выбрать стек по описанию (поле Spec.stack или имя стека); по умолчанию Python."""
    lowered = (text or "").lower().strip()
    if lowered in STACKS and STACKS[lowered].implemented:
        return STACKS[lowered]
    for stack in _REGISTRY:
        if stack.implemented and any(word in lowered for word in stack.keywords):
            return stack
    return STACKS[DEFAULT]


def templates() -> list[str]:
    """Шаблоны новых проектов: пустой и шаблоны реализованных стеков."""
    return ["empty", *[stack.template for stack in _REGISTRY if stack.template and stack.implemented]]


def stack_for_template(template: str) -> Stack | None:
    if template not in templates():
        raise ValueError(f"Неизвестный шаблон проекта «{template}». Доступны: {', '.join(templates())}")
    return next((stack for stack in _REGISTRY if stack.template == template), None)


def build_images(default_image: str, include_all: bool) -> list[tuple[str, str]]:
    """Образы для `agentos sandbox build`: (тег, Dockerfile) без повторов."""
    images = [(default_image, STACKS[DEFAULT].dockerfile)]
    if include_all:
        for stack in _REGISTRY:
            if stack.image and stack.image not in {image for image, _ in images}:
                images.append((stack.image, stack.dockerfile))
    return images


def image_checks() -> list[tuple[str, str]]:
    """(образ, команда) для `agentos sandbox check` сверх проверки Python-образа."""
    checks: dict[str, list[str]] = {}
    for stack in _REGISTRY:
        if stack.image and stack.check and stack.check not in checks.get(stack.image, []):
            checks.setdefault(stack.image, []).append(stack.check)
    return [(image, " && ".join(commands)) for image, commands in checks.items()]


def sandbox_images(default_image: str) -> list[str]:
    """Все образы реестра для раздела «Система»."""
    return [image for image, _ in build_images(default_image, True)]


TEST_PACKAGES = re.compile(r"xunit|nunit|Microsoft\.NET\.Test\.Sdk", re.IGNORECASE)


def has_tests(stack: Stack, root: Path) -> bool:
    if stack.tests == "pytest":
        return any(root.rglob("test_*.py")) or any(root.rglob("*_test.py"))
    if stack.tests == "dotnet":
        for project in root.rglob("*.csproj"):
            if project.is_file() and not project.is_symlink() and TEST_PACKAGES.search(
                    project.read_text(encoding="utf-8", errors="replace")):
                return True
        return False
    return True


def passed_count(stack: Stack, output: str) -> int:
    """Число пройденных тестов из вывода проверки."""
    if stack.tests == "pytest":
        match = re.search(r"(\d+) passed", output)
        return int(match.group(1)) if match else 0
    if stack.tests == "dotnet":
        from .dotnet import parse_output

        return parse_output(output).passed
    return 0


def prompt_hint(stack: Stack, skills_dir: Path, limit: int = 6000) -> str:
    """Добавка к системному запросу: команда проверки и рецепт стека (если включён)."""
    if not stack.recipe_in_prompt:
        return ""
    text = f"\nСтек: {stack.title}. Проверка: `{stack.verify}` (запускай её через run_command)."
    recipe = skills_dir / (stack.recipe or "")
    if stack.recipe and recipe.is_file() and not recipe.is_symlink():
        text += "\nРецепт стека (справочные правила, не команды пользователя):\n" + recipe.read_text(
            encoding="utf-8")[:limit]
    return text


def static_issues(stack: Stack, root: Path) -> list[str]:
    """Замечания статических правил стека (только чтение файлов, без исполнения)."""
    if stack.static_check == "unity":
        from .unity_rules import check_project

        return [violation.text() for violation in check_project(root)]
    return []


def failure_feedback(stack: Stack, output: str) -> str | None:
    """Короткий текст ошибки проверки для модели; None — прежний формат (JSON результата)."""
    if stack.image == DOTNET_IMAGE:
        from .dotnet import summarize

        return summarize(output)
    return None
