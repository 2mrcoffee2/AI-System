from pathlib import Path

from agentos.agent.escalation import resolve_failure
from agentos.agent.planner import PlanStep
from agentos.core.config import Config
from agentos.projects.project import Project


def test_escalation_moves_through_local_levels(tmp_path):
    cfg = Config.model_validate({"roles": {"fast": {"model": "f"}, "coder": {"model": "c"}}})
    step = PlanStep(id="a", title="функция", verify_cmd="true")
    calls = []

    def run(role, instruction):
        calls.append(role)
        return "done" if len(calls) == 3 else "verify_failed"

    project = Project("p", Path(tmp_path), "confidential")
    result = resolve_failure(step, "ошибка", "fast", cfg, project, run, None)
    assert result.level == "stronger" and result.attempts == 3
    assert calls == ["fast", "fast", "coder"]


def test_confidential_never_calls_cloud(tmp_path):
    cfg = Config.model_validate({"roles": {"fast": {"model": "f"}}})
    step = PlanStep(id="a", title="функция", verify_cmd="true")
    project = Project("secret", Path(tmp_path), "confidential")

    def forbidden(*args, **kwargs):
        raise AssertionError("Облако не должно вызываться")

    result = resolve_failure(step, "ошибка", "fast", cfg, project,
                             lambda role, instruction: "error", forbidden, forbidden)
    assert result.level == "human"
