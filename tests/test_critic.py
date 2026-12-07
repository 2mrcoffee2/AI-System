from types import SimpleNamespace

from agentos.agent.critic import Verdict, review_step
from agentos.agent.orchestrator import Spec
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


def test_blender_critic_sees_current_setup_when_only_framing_changed(tmp_path):
    from agentos.core.stacks import get

    script = "import bpy\nbpy.ops.mesh.primitive_cube_add()\nbpy.context.scene.camera = camera"
    (tmp_path / "model.py").write_text(script, encoding="utf-8")
    criterion = "model.py настраивает объекты и камеру сцены Blender через bpy"

    class Fake:
        def chat(self, role, messages, **kwargs):
            assert "Текущее содержимое model.py" in messages[-1]["content"]
            assert script in messages[-1]["content"]
            assert "существующей сцене Blender" in messages[-1]["content"]
            return SimpleNamespace(parsed=Verdict.model_validate({
                "pass": True, "criteria": [{"criterion": criterion, "met": True}]}))

    verdict = review_step(Spec(goal="Исправить ракурс", acceptance_criteria=[criterion]), "+ camera.location.z += 5",
                          tmp_path, None, Fake(), stack=get("3d"))
    assert verdict.passed
