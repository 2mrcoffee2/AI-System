from types import SimpleNamespace

from agentos.critic import Verdict, review_step
from agentos.orchestrator import Spec
from agentos.tools.sandbox import ExecResult


def test_critic_rejects_failed_linter_even_when_model_passes(tmp_path):
    class Executor:
        def run(self, cmd, timeout_s):
            if cmd.startswith("ruff"):
                return ExecResult(1, "main.py:3: E501", "")
            return ExecResult(0, "1 passed", "")

    class Fake:
        def chat(self, role, messages, **kwargs):
            assert kwargs["schema"] is Verdict
            assert kwargs["think"] is False
            return SimpleNamespace(parsed=Verdict.model_validate({"pass": True, "issues": []}))

    verdict = review_step(Spec(goal="задача"), "+плохая строка", tmp_path, Executor(), Fake())
    assert not verdict.passed
    assert verdict.issues[0].file == "main.py" and verdict.issues[0].line == 3


def test_critic_accepts_good_step(tmp_path):
    class Executor:
        def run(self, cmd, timeout_s):
            return ExecResult(0, "1 passed", "")

    class Fake:
        def chat(self, role, messages, **kwargs):
            return SimpleNamespace(parsed=Verdict.model_validate({"pass": True, "issues": []}))

    assert review_step(Spec(goal="задача"), "+хорошая строка", tmp_path, Executor(), Fake()).passed
