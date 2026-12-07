"""T19.5: ступени проверки задачи и защита от зацикливания.

Порядок: быстрая (синтаксис и неопределённые имена изменённых файлов) → точечные
тесты (прежде упавшие и связанные с изменёнными файлами) → полный набор → Critic.
Ранние ступени только экономят время на заведомо сломанном коде: `done` по-прежнему
достижим лишь после полного набора и Critic (это проверяет движок).
"""

from __future__ import annotations

import hashlib
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path

from ..tools.base import ERROR_LINE

FAST, TARGETED, FULL, CRITIC = "fast", "targeted", "full", "critic"
GATE_TITLES = {FAST: "быстрая проверка (синтаксис)", TARGETED: "точечные тесты",
               FULL: "полный набор тестов", CRITIC: "Critic"}
# Разбор Python без записи .pyc: рабочая папка может быть смонтирована только для чтения.
SYNTAX_SCRIPT = "import ast,sys\nfor f in sys.argv[1:]:\n    ast.parse(open(f,'rb').read(), f)"
FAILED_TEST = re.compile(r"^(?:FAILED|ERROR) (\S+\.py(?:::\S+)?)", re.MULTILINE)
SKIP_DIRS = {".git", ".agentos-deps", ".agentos-node", "node_modules", "__pycache__", ".venv"}
MAX_TARGETED = 30
STREAK_LIMIT = 3


def _python_files(root: Path, changed: list[str]) -> list[str]:
    return [path for path in changed if path.endswith(".py") and (root / path).is_file()]


def fast_command(stack, root: Path, changed: list[str]) -> str | None:
    """Синтаксис и F82 (неопределённые имена) только изменённых .py; None — ступень не нужна."""
    if stack.tests != "pytest":
        return None
    files = _python_files(root, changed)
    if not files:
        return None
    quoted = " ".join(shlex.quote(path) for path in files)
    return (f"python -c {shlex.quote(SYNTAX_SCRIPT)} {quoted} && "
            f"python -m ruff check --no-cache --select E9,F63,F7,F82 {quoted}")


def _test_files(root: Path) -> list[Path]:
    found = []
    for path in root.rglob("*.py"):
        if SKIP_DIRS & set(path.relative_to(root).parts):
            continue
        if path.name.startswith("test_") or path.name.endswith("_test.py"):
            found.append(path)
    return found


def targeted_tests(stack, root: Path, changed: list[str], previous_failures: list[str]) -> list[str]:
    """Сначала прежде упавшие тесты, затем изменённые тестовые файлы и тесты изменённых модулей."""
    if stack.tests != "pytest":
        return []
    selected: list[str] = []

    def add(item: str) -> None:
        if item not in selected and len(selected) < MAX_TARGETED:
            selected.append(item)

    for test_id in previous_failures:
        if (root / test_id.split("::", 1)[0]).is_file():
            add(test_id)
    tests = _test_files(root)
    for path in _python_files(root, changed):
        name = Path(path).name
        if name.startswith("test_") or name.endswith("_test.py"):
            add(path)
            continue
        stem = Path(path).stem
        for test in tests:
            if test.name in {f"test_{stem}.py", f"{stem}_test.py"}:
                add(test.relative_to(root).as_posix())
    return selected


def targeted_command(tests: list[str]) -> str | None:
    if not tests:
        return None
    return "python -m pytest -q -p no:cacheprovider " + " ".join(shlex.quote(test) for test in tests)


def early_gates(stack, root: Path, changed: list[str], previous_failures: list[str]) -> list[tuple[str, str]]:
    gates = []
    fast = fast_command(stack, root, changed)
    if fast:
        gates.append((FAST, fast))
    targeted = targeted_command(targeted_tests(stack, root, changed, previous_failures))
    if targeted:
        gates.append((TARGETED, targeted))
    return gates


def failed_tests(output: str) -> list[str]:
    """Идентификаторы упавших тестов из сводки pytest (FAILED/ERROR ...)."""
    seen: list[str] = []
    for match in FAILED_TEST.finditer(output):
        if match.group(1) not in seen:
            seen.append(match.group(1))
    return seen


def _normalized(line: str) -> str:
    return re.sub(r"0x[0-9a-fA-F]+|\d+", "N", line.strip())


def signature(stage: str, output: str) -> str:
    """Отпечаток провала: ступень, набор упавших тестов и первая строка ошибки без чисел."""
    first_error = next((line for line in output.splitlines() if ERROR_LINE.search(line)), "")
    text = "\n".join([stage, *sorted(failed_tests(output)), _normalized(first_error)])
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


@dataclass
class LoopGuard:
    """Считает одинаковые провалы подряд и выдаёт следующую стратегию.

    Стратегии по порядку, каждая не больше одного раза: сильнее роль, свежий контекст,
    вопрос человеку (задача останавливается).
    """
    last: str | None = None
    streak: int = 0
    used: list[str] = field(default_factory=list)

    def record(self, sig: str) -> int:
        self.streak = self.streak + 1 if sig == self.last else 1
        self.last = sig
        return self.streak

    def reset(self) -> None:
        self.last, self.streak = None, 0

    def next_strategy(self, can_escalate: bool) -> str:
        for strategy in ("escalate", "fresh"):
            if strategy in self.used or (strategy == "escalate" and not can_escalate):
                continue
            self.used.append(strategy)
            return strategy
        self.used.append("clarify")
        return "clarify"
