from types import SimpleNamespace

import pytest

from agentos.agent.orchestrator import Spec, intake


@pytest.mark.parametrize("prompt", [
    "Сделай калькулятор",
    "Исправь парсер CSV",
    "Создай консольную утилиту для логов",
])
def test_intake_returns_valid_spec(prompt):
    class Fake:
        cfg = SimpleNamespace(roles={"small": object()})

        def chat(self, role, messages, **kwargs):
            assert role == "small"
            return SimpleNamespace(parsed=Spec(goal=prompt, acceptance_criteria=["проверка проходит"]))

    assert intake(prompt, Fake()).goal == prompt


def test_intake_no_ask_limits_questions():
    class Fake:
        cfg = SimpleNamespace(roles={"fast": object()})

        def chat(self, role, messages, **kwargs):
            return SimpleNamespace(parsed=Spec(goal="задача", open_questions=[f"вопрос {i}" for i in range(8)]))

    spec = intake("задача", Fake(), no_ask=True)
    assert spec.open_questions == []
    assert len(spec.assumptions) == 5
