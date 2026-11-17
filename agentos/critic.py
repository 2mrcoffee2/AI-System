"""Независимая проверка шага: команды в песочнице и вердикт модели."""

from __future__ import annotations

import re
from pathlib import Path

from pydantic import BaseModel, Field

from .orchestrator import Spec
from .tools.sandbox import Executor


class Issue(BaseModel):
    file: str
    line: int = Field(ge=0)
    description: str


class Verdict(BaseModel):
    passed: bool = Field(alias="pass")
    issues: list[Issue] = Field(default_factory=list)


def _issue_from_output(command: str, output: str) -> Issue:
    match = re.search(r"([^\s:]+):(\d+):", output)
    path = match.group(1) if match else "<project>"
    line = int(match.group(2)) if match else 0
    return Issue(file=path, line=line, description=f"{command}: {output[:500]}")


def review_commands(root: Path, require_tests: bool, stack=None) -> list[str]:
    """Команды проверки Critic по стеку; для Python — ruff, pytest и mypy, как раньше."""
    if stack is not None and stack.review != "python":
        return []
    commands = ["ruff check ."]
    if require_tests or any(root.rglob("test_*.py")):
        commands.append("python -m pytest -q")
    pyproject = root / "pyproject.toml"
    if pyproject.is_file() and "[tool.mypy]" in pyproject.read_text(encoding="utf-8"):
        commands.insert(1, "mypy .")
    return commands


def review_step(spec: Spec, diff: str, workspace: str | Path, executor: Executor,
                router, role: str = "heavy", require_tests: bool = True, stack=None) -> Verdict:
    """Запустить проверки и запросить у Critic независимый вердикт по diff."""
    root = Path(workspace)
    commands = review_commands(root, require_tests, stack)
    failures: list[Issue] = []
    outputs = []
    for command in commands:
        result = executor.run(command, 300)
        output = result.stdout + "\n" + result.stderr
        outputs.append(f"{command}: код {result.exit_code}\n{output[:2000]}")
        if result.exit_code != 0 or result.timed_out:
            failures.append(_issue_from_output(command, output))
    messages = [{"role": "system", "content": "Ты независимый проверяющий. Не используй рассуждения автора. Оцени diff по критериям и верни JSON по схеме."},
                {"role": "user", "content": "Критерии: " + repr(spec.acceptance_criteria)
                 + "\nИзменения:\n" + diff[:12000] + "\nПроверки:\n" + "\n".join(outputs)}]
    verdict = router.chat(role, messages, schema=Verdict, think=False).parsed
    if failures:
        verdict.passed = False
        verdict.issues.extend(failures)
    return verdict
