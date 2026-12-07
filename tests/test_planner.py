from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from agentos.agent.orchestrator import Spec
from agentos.agent.planner import Plan, build_plan


@pytest.mark.parametrize("steps", [
    [],
    [{"id": "a", "title": "шаг", "verify_cmd": ""}],
    [{"id": "a", "title": "шаг", "verify_cmd": "true", "depends_on": ["b"]},
     {"id": "b", "title": "шаг", "verify_cmd": "true", "depends_on": ["a"]}],
])
def test_plan_rejects_invalid_graph(steps):
    with pytest.raises(ValidationError):
        Plan.model_validate({"steps": steps})


def test_build_plan_uses_repo_map_and_dependencies():
    expected = Plan.model_validate({"steps": [
        {"id": "a", "title": "создать модуль", "files": ["main.py"], "verify_cmd": "python -m pytest -q"},
        {"id": "b", "title": "добавить тест", "depends_on": ["a"],
         "files": ["test_main.py"], "verify_cmd": "python -m pytest -q"},
    ]})

    class Fake:
        def role(self, name):
            return SimpleNamespace(num_ctx=8192)

        def chat(self, role, messages, **kwargs):
            assert role == "heavy" and kwargs["think"] is True
            assert "main.py" in messages[-1]["content"]
            assert "Python CLI" in messages[-1]["content"]
            return SimpleNamespace(parsed=expected)

    assert build_plan(Spec(goal="задача"), Fake(), "main.py", "Python CLI") == expected
