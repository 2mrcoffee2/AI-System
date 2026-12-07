"""T19.8: метрики задач — сбор из журнала, агрегация, agentos stats, /system/stats с пустым состоянием."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from agentos import cli
from agentos.core import task_stats
from agentos.core.config import Config
from agentos.core.state import Store
from agentos.panel.panel import create_app


def at(seconds):
    return f"2026-11-19T10:{seconds // 60:02d}:{seconds % 60:02d}+00:00"


def record(store, task, events):
    """Записать журнал задачи с заданными метками времени: (секунда, компонент, данные)."""
    with store.connection() as db:
        for second, component, payload in events:
            db.execute("INSERT INTO events(task_id,timestamp,component,payload) VALUES(?,?,?,?)",
                       (task, at(second), component, json.dumps(payload, ensure_ascii=False)))


def action(store, task, action_id, payload, start, end, result=None, status="finished"):
    with store.connection() as db:
        db.execute("INSERT INTO actions(id,task_id,payload,status,result) VALUES(?,?,?,?,?)",
                   (action_id, task, json.dumps(payload), status, json.dumps(result or {"ok": True})))
    record(store, task, [(start, "action", {"action_id": action_id, "status": "running"}),
                         (end, "action", {"action_id": action_id, "status": status})])


def finish(store, task, status):
    store.transition(task, "running")
    store.transition(task, status)


def metrics(role, prompt, completion, seconds, stage="model"):
    return {"stage": stage, "role": role, "model": "m", "duration_s": seconds,
            "prompt_tokens": prompt, "completion_tokens": completion}


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path / "state.sqlite")
    with store.connection() as db:
        db.execute("DELETE FROM events")
    # Задача 1: готово с одним провалом проверки и сменой стратегии.
    one = store.create("первая", project_id="p1")
    record(store, one, [(0, "state", {"status": "running"})])
    action(store, one, "a1", {"stage": "plan"}, 0, 30)
    record(store, one, [(30, "model_metrics", metrics("coder", 1000, 200, 30, "plan"))])
    action(store, one, "a2", {"stage": "model"}, 30, 50)
    record(store, one, [(50, "model_metrics", metrics("coder", 3000, 300, 20))])
    action(store, one, "a3", {"stage": "tool", "tool": "write_file"}, 50, 51)
    action(store, one, "a4", {"stage": "tool", "tool": "read_file"}, 51, 53)
    action(store, one, "a5", {"stage": "verify", "gate": "targeted"}, 53, 55)
    record(store, one, [(55, "gate", {"gate": "targeted", "ok": False}),
                        (56, "strategy_change", {"strategy": "escalate"}),
                        (80, "model_metrics", metrics("heavy", 5000, 500, 24))])
    action(store, one, "a6", {"stage": "verify", "gate": "full"}, 80, 84)
    record(store, one, [(84, "gate", {"gate": "full", "ok": True}),
                        (90, "final_review", {"critic_passed": True, "solved": True})])
    finish(store, one, "done")
    # Задача 2: проверка не пройдена; запись ждала подтверждения человека 1000 с — в стадии не входит.
    two = store.create("вторая", project_id="p2")
    record(store, two, [(100, "state", {"status": "running"})])
    action(store, two, "b1", {"stage": "tool", "tool": "write_file"}, 100, 1100, {"deferred": True})
    action(store, two, "b2", {"stage": "verify", "gate": "full"}, 1100, 1110)
    record(store, two, [(1110, "gate", {"gate": "full", "ok": False}),
                        (1111, "model_metrics", metrics("coder", 2000, 100, 10))])
    finish(store, two, "verify_failed")
    # Задача 3 ещё в очереди — в статистику не входит.
    store.create("в очереди", project_id="p1")
    return store, one, two


def test_task_metrics_from_journal(store):
    store, one, two = store
    first = task_stats.task_metrics(store, one)
    assert first["outcome"] == "done" and first["project_id"] == "p1"
    assert first["stages"] == {"plan": 30.0, "model": 20.0, "write": 1.0, "tool": 2.0, "verify": 6.0, "critic": 6.0}
    assert first["roles"]["coder"] == {"calls": 2, "prompt_tokens": 4000, "completion_tokens": 500, "model_s": 50.0}
    assert first["roles"]["heavy"]["calls"] == 1 and first["model_calls"] == 3
    assert first["prompt_tokens"] == 9000 and first["completion_tokens"] == 1000
    assert first["retries"] == 1 and first["strategy_changes"] == 1
    second = task_stats.task_metrics(store, two)
    assert "write" not in second["stages"] and second["stages"]["verify"] == 10.0
    assert second["retries"] == 1 and second["outcome"] == "verify_failed"


def test_aggregate_over_finished_tasks(store):
    store, _, _ = store
    rows = task_stats.collect(store)
    assert len(rows) == 2  # задача в очереди не учитывается
    summary = task_stats.aggregate(rows)
    assert summary["tasks"] == 2 and summary["success_rate"] == 0.5
    assert summary["outcomes"] == {"done": 1, "verify_failed": 1}
    assert summary["tokens_per_task"] == round((10000 + 2100) / 2)
    assert summary["retries_per_task"] == 1.0 and summary["strategy_changes"] == 1
    assert list(summary["stages"]) == ["plan", "model", "write", "tool", "verify", "critic"]
    assert summary["stages"]["verify"] == {"title": "проверка", "median_s": 8.0, "total_s": 16.0, "tasks": 2}
    assert summary["roles"]["coder"]["calls"] == 3 and summary["roles"]["coder"]["model_s"] == 60.0
    only = task_stats.aggregate(task_stats.collect(store, project_id="p2"))
    assert only["tasks"] == 1 and only["outcomes"] == {"verify_failed": 1}


def test_empty_summary_and_text():
    empty = task_stats.aggregate([])
    assert empty["tasks"] == 0 and empty["success_rate"] is None and empty["stages"] == {}
    assert "пока нет" in task_stats.render_text(empty)


def test_profile_stage_durations_use_same_spans(store):
    from agentos.core import perf

    store, _, _ = store
    names = {row.name: row.value for row in perf.stage_durations(store, source="x")}
    assert names["стадия «проверка» (медиана по 3)"] == 4.0
    assert not any("другие инструменты" in name for name in names)  # прежний состав замера


def test_cli_stats(store, tmp_path, monkeypatch, capsys):
    data_store, _, _ = store
    monkeypatch.setenv("AGENTOS_DATA", str(data_store.path.parent))
    router = SimpleNamespace(cfg=Config.model_validate({"roles": {"coder": {"model": "m"}}}))
    assert cli.cmd_stats(router, SimpleNamespace(project=None, limit=200, json=False, tasks=False)) == 0
    text = capsys.readouterr().out
    assert "Задач: 2" in text and "успешно: 50%" in text and "проверка" in text and "heavy" in text
    assert cli.cmd_stats(router, SimpleNamespace(project="p1", limit=200, json=True, tasks=True)) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["summary"]["tasks"] == 1 and data["tasks"][0]["outcome"] == "done"
    monkeypatch.setenv("AGENTOS_DATA", str(tmp_path / "missing"))
    assert cli.cmd_stats(router, SimpleNamespace(project=None, limit=10, json=False, tasks=False)) == 0
    assert "появится после первой задачи" in capsys.readouterr().out
    with pytest.raises(SystemExit) as stop:
        cli.main(["stats", "--help"])
    assert stop.value.code == 0 and "--project" in capsys.readouterr().out


def test_panel_stats_endpoint_empty_and_filled(tmp_path):
    cfg = Config.model_validate({"roles": {"coder": {"model": "m"}}})
    app = create_app(SimpleNamespace(cfg=cfg), tmp_path / "data", token="t")
    client = TestClient(app)
    headers = {"Authorization": "Bearer t", "Host": "localhost"}
    assert client.get("/system/stats", headers={"Host": "localhost"}).status_code == 401
    empty = client.get("/system/stats", headers=headers).json()
    assert empty["tasks"] == 0 and empty["stages"] == {} and empty["roles"] == {}
    store = app.state.worker.store
    task = store.create("x", project_id="p1")
    record(store, task, [(0, "model_metrics", metrics("coder", 10, 5, 1.5))])
    finish(store, task, "done")
    filled = client.get("/system/stats", headers=headers).json()
    assert filled["tasks"] == 1 and filled["success_rate"] == 1.0 and filled["roles"]["coder"]["calls"] == 1
    assert client.get("/system/stats?project_id=other", headers=headers).json()["tasks"] == 0
    assert client.get("/system/stats?limit=0", headers=headers).status_code == 422
