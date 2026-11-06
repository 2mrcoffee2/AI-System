from agentos.execution import execute_plan
from agentos.planner import Plan


def test_failed_step_rolls_back_only_its_changes(tmp_path):
    plan = Plan.model_validate({"steps": [
        {"id": "first", "title": "создать", "verify_cmd": "true"},
        {"id": "second", "title": "сломать", "depends_on": ["first"], "verify_cmd": "false"},
    ]})

    def run_step(step, ws, context):
        (ws.root / f"{step.id}.txt").write_text(step.id)
        return "done" if step.id == "first" else "verify_failed"

    root = tmp_path / "workspace"
    result = execute_plan(plan, None, root, tmp_path / "data", run_step=run_step)
    assert result[-1] == {"id": "second", "status": "verify_failed", "rolled_back": True}
    assert (root / "first.txt").is_file()
    assert not (root / "second.txt").exists()
