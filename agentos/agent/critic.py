"""Независимая проверка шага: команды в песочнице и вердикт модели."""

from __future__ import annotations

import re
from pathlib import Path

from pydantic import BaseModel, Field

from ..tools.base import ToolError
from ..tools.sandbox import Executor
from ..tools.workspace import Workspace
from .orchestrator import Spec


class Issue(BaseModel):
    file: str
    line: int = Field(ge=0)
    description: str


class CriterionCheck(BaseModel):
    """T19.9: вердикт по одному критерию приёмки с доказательством."""
    criterion: str
    met: bool
    evidence: str = ""


class Verdict(BaseModel):
    passed: bool = Field(alias="pass")
    issues: list[Issue] = Field(default_factory=list)
    criteria: list[CriterionCheck] = Field(default_factory=list)


def split_criteria(text: str) -> list[str]:
    """Критерии приёмки по отдельности: строки, пункты списка или «;»."""
    parts = []
    for line in (text or "").replace(";", "\n").splitlines():
        item = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line).strip()
        if item:
            parts.append(item)
    return parts


def apply_criteria(verdict: Verdict, criteria: list[str]) -> Verdict:
    """Невыполненный или пропущенный критерий — провал с понятным замечанием.

    Если Critic не вернул разбор по критериям совсем, вердикт остаётся прежним
    (старые модели и подставные ответы), но пропуск части критериев не прощается.
    """
    if not verdict.criteria:
        return verdict
    for check in verdict.criteria:
        if not check.met:
            verdict.passed = False
            verdict.issues.append(Issue(file="<критерии>", line=0,
                                        description=f"Критерий не выполнен: {check.criterion}. {check.evidence}".strip()))
    covered = " ".join(check.criterion.lower() for check in verdict.criteria)
    for criterion in criteria:
        if criterion.lower()[:40] not in covered:
            verdict.passed = False
            verdict.issues.append(Issue(file="<критерии>", line=0, description=f"Критерий не проверен: {criterion}"))
    return verdict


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
    criteria = [item for text in spec.acceptance_criteria for item in split_criteria(text)]
    listed = "\n".join(f"{index}. {item}" for index, item in enumerate(criteria, 1)) or "(критерии не заданы)"
    evidence = diff[:12000]
    evidence_title = "Изменения"
    if stack is not None and stack.name == "3d":
        try:
            with Workspace(root).open_file("model.py", "rb") as source:
                content = source.read(12001)
        except (OSError, ToolError) as error:
            return Verdict.model_validate({"pass": False, "issues": [
                {"file": "model.py", "line": 0, "description": f"Сценарий недоступен: {type(error).__name__}"}]})
        evidence_title = "Текущее содержимое model.py"
        evidence = content[:12000].decode("utf-8", errors="replace")
        if len(content) > 12000:
            evidence += "\n[Остаток файла сокращён]"
        outputs.append("Камера может настраиваться в существующей сцене Blender.")
    messages = [{"role": "system", "content": (
                    "Ты независимый проверяющий. Не используй рассуждения автора. Оцени предоставленный код по критериям и верни "
                    "JSON по схеме. Для каждого критерия приёмки верни отдельный элемент criteria: criterion "
                    "(текст критерия), met (выполнен ли) и evidence (файл и строка или вывод проверки). "
                    "pass=true только если выполнены все критерии и проверки прошли.")},
                {"role": "user", "content": "Критерии приёмки:\n" + listed
                 + f"\n{evidence_title}:\n" + evidence + "\nПроверки:\n" + "\n".join(outputs)}]
    verdict = apply_criteria(router.chat(role, messages, schema=Verdict, think=False).parsed, criteria)
    if failures:
        verdict.passed = False
        verdict.issues.extend(failures)
    return verdict
