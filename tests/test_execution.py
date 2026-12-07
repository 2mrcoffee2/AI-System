from agentos.agent.execution import execute_plan
from agentos.agent.planner import Plan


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


def test_critic_failure_rolls_back_step(tmp_path):
    plan = Plan.model_validate({"steps": [
        {"id": "first", "title": "создать", "verify_cmd": "true"},
    ]})

    def run_step(step, ws, context):
        (ws.root / "bad.py").write_text("pass")
        return "done"

    result = execute_plan(plan, None, tmp_path / "work", tmp_path / "data",
                          run_step=run_step, review=lambda step, diff: False)
    assert result[-1]["status"] == "critic_failed"
    assert not (tmp_path / "work" / "bad.py").exists()


def test_recovery_starts_from_previous_snapshot(tmp_path):
    plan = Plan.model_validate({"steps": [
        {"id": "first", "title": "создать", "verify_cmd": "true"},
    ]})
    root = tmp_path / "work"

    def run_step(step, ws, context):
        (ws.root / "failed.txt").write_text("ошибка")
        return "verify_failed"

    def recover(step, reason):
        assert not (root / "failed.txt").exists()
        (root / "good.txt").write_text("готово")
        return "done"

    result = execute_plan(plan, None, root, tmp_path / "data",
                          run_step=run_step, recover=recover)
    assert result[0]["status"] == "done"
    assert (root / "good.txt").is_file()
