"""F4.3: вторая попытка оркестратора получает диагностику провала сама, без ручной передачи traceback."""

from agentos.agent import execution
from agentos.agent.execution import execute_plan, last_verify_diagnostic
from agentos.agent.planner import Plan
from agentos.core.state import Store


def test_last_verify_diagnostic_summarizes_last_failed_verify(tmp_path):
    store = Store(tmp_path / "state.sqlite")
    task_id = store.create("задача", "")
    action = store.begin_action(task_id, {"stage": "verify", "step": 1, "gate": "full",
                                         "command": "pytest"})
    output = "FAILED tests/test_x.py::test_one - AssertionError: boom\n" + "шум\n" * 50
    store.finish_action(action, {"exit_code": 1, "stdout": output, "stderr": "", "timed_out": False})
    diagnostic = last_verify_diagnostic(store, task_id)
    assert "AssertionError: boom" in diagnostic
    assert "FAILED tests/test_x.py::test_one" in diagnostic


def test_last_verify_diagnostic_empty_without_verify_action(tmp_path):
    store = Store(tmp_path / "state.sqlite")
    task_id = store.create("задача", "")
    assert last_verify_diagnostic(store, task_id) == ""


def test_recover_receives_diagnostic_automatically(tmp_path, monkeypatch):
    """Вторая попытка (recover) получает traceback первой попытки без ручной передачи."""
    plan = Plan.model_validate({"steps": [
        {"id": "first", "title": "создать", "verify_cmd": "pytest"},
    ]})
    captured_reasons = []

    def fake_default_run_step(router, data_dir, ws, step, context, sandbox_image=None):
        (ws.root / "bad.txt").write_text("плохо")
        return "verify_failed", "Тип ошибки: логика. AssertionError: x != y на test_calc.py:12"

    monkeypatch.setattr(execution, "_default_run_step", fake_default_run_step)

    work = tmp_path / "work"

    def recover(step, reason):
        captured_reasons.append(reason)
        (work / "good.txt").write_text("готово")
        return "done"

    result = execute_plan(plan, None, work, tmp_path / "data", recover=recover)
    assert result[-1]["status"] == "done"
    assert len(captured_reasons) == 1
    assert "AssertionError: x != y" in captured_reasons[0]
    assert "test_calc.py:12" in captured_reasons[0]
    assert "verify_failed" in captured_reasons[0]


def test_recover_falls_back_to_bare_status_for_custom_run_step(tmp_path):
    """Подставной run_step в тестах не даёт диагностики — reason остаётся прежним статусом."""
    plan = Plan.model_validate({"steps": [
        {"id": "first", "title": "создать", "verify_cmd": "true"},
    ]})
    captured_reasons = []

    def run_step(step, ws, context):
        return "verify_failed"

    def recover(step, reason):
        captured_reasons.append(reason)
        return "done"

    execute_plan(plan, None, tmp_path / "work", tmp_path / "data", run_step=run_step, recover=recover)
    assert captured_reasons == ["verify_failed"]
