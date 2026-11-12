"""Офлайн-проверка маршрутов панели и восстановления журнала."""

import asyncio
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from agentos.config import Config
from agentos.panel import ApprovalDecision, NewTask, PanelWorker, create_app


class FakeRouter:
    cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}}})


def test_panel_task_cancel_and_journal_survive_restart(tmp_path):
    app = create_app(FakeRouter(), tmp_path / "data", token="test-token")
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-token", "Host": "localhost"}
    assert client.get("/tasks", headers={"Host": "localhost"}).status_code == 401
    assert client.get("/tasks", headers={**headers, "Origin": "http://evil.example"}).status_code == 403
    response = client.post("/tasks", headers=headers, json={"request": "тестовая задача"})
    assert response.status_code == 200
    task_id = response.json()["id"]
    assert client.get(f"/tasks/{task_id}", headers=headers).json()["status"] == "queued"
    assert client.post(f"/tasks/{task_id}/cancel", headers=headers).json() == {"ok": True}

    reopened = create_app(FakeRouter(), tmp_path / "data", token="test-token")
    reopened_client = TestClient(reopened)
    assert reopened_client.get(f"/tasks/{task_id}", headers=headers).json()["status"] == "cancelled"
    route = next(item for item in reopened.routes if getattr(item, "path", None) == "/tasks/{task_id}/events")

    class ConnectedRequest:
        async def is_disconnected(self):
            return False

    async def first_event():
        response = await route.endpoint(task_id, ConnectedRequest(), after=0)
        event = await response.body_iterator.__anext__()
        await response.body_iterator.aclose()
        return event

    event = asyncio.run(first_event())
    payload = json.loads(event.split("data: ", 1)[1])
    assert json.loads(payload["payload"])["status"] == "queued"


def test_approval_is_bound_to_one_action_and_rejection(tmp_path):
    worker = PanelWorker(FakeRouter(), tmp_path / "data")
    task_id = worker.store.create("задача")
    worker.store.transition(task_id, "running")
    worker.cancel_events[task_id] = threading.Event()
    results = []

    def request(arguments):
        results.append(worker._confirm(task_id, "run_command", arguments))

    first = threading.Thread(target=request, args=({"cmd": "false"},))
    first.start()
    while not worker.approvals(task_id):
        time.sleep(0.01)
    approval = worker.approvals(task_id)[0]
    assert approval["arguments"] == {"cmd": "false"}
    assert not worker.decide(task_id, ApprovalDecision(approval_id="wrong", approved=True))
    assert worker.decide(task_id, ApprovalDecision(approval_id=approval["approval_id"], approved=False))
    first.join(timeout=2)
    assert results == [False]

    second = threading.Thread(target=request, args=({"cmd": "true"},))
    second.start()
    while not worker.approvals(task_id):
        time.sleep(0.01)
    replacement = worker.approvals(task_id)[0]
    assert replacement["arguments"] == {"cmd": "true"}
    assert not worker.decide(task_id, ApprovalDecision(approval_id=approval["approval_id"], approved=True))
    assert worker.decide(task_id, ApprovalDecision(approval_id=replacement["approval_id"], approved=True))
    second.join(timeout=2)
    assert results == [False, True]


@pytest.mark.security
def test_unknown_action_is_not_requeued_after_panel_restart(tmp_path):
    worker = PanelWorker(FakeRouter(), tmp_path / "data")
    task_id = worker.add(NewTask(request="опасное действие"))
    worker.store.transition(task_id, "running")
    action_id = worker.store.begin_action(task_id, {"stage": "tool", "tool": "write_file"})
    with worker.store.connection() as db:
        db.execute("UPDATE tasks SET owner_pid=?, owner_start=? WHERE id=?",
                   (99999999, "stale", task_id))
    restarted = PanelWorker(FakeRouter(), tmp_path / "data")
    try:
        restarted.start()
        assert restarted.store.task(task_id)["status"] == "interrupted"
        with restarted.store.connection() as db:
            assert db.execute("SELECT status FROM actions WHERE id=?", (action_id,)).fetchone()[0] == "unknown"
    finally:
        restarted.stop()


def test_active_cancellation_shows_pending_state(tmp_path):
    worker = PanelWorker(FakeRouter(), tmp_path / "data")
    task_id = worker.add(NewTask(request="долгая команда"))
    worker.store.transition(task_id, "running")
    worker.cancel(task_id)
    assert worker.store.task(task_id)["status"] == "cancel_requested"
    assert worker.cancel_events[task_id].is_set()
    worker.store.transition(task_id, "cancelled")
    assert worker.store.task(task_id)["status"] == "cancelled"


@pytest.mark.security
def test_worker_records_error_type_without_exception_text(tmp_path, monkeypatch):
    worker = PanelWorker(FakeRouter(), tmp_path / "data")
    task_id = worker.add(NewTask(request="задача"))

    def broken_run(*args, **kwargs):
        raise RuntimeError("SECRET_TOKEN_from_worker")

    monkeypatch.setattr("agentos.panel.TaskService.run", broken_run)
    try:
        worker.start()
        for _ in range(200):
            if worker.store.task(task_id)["status"] == "error":
                break
            time.sleep(0.01)
        assert worker.store.task(task_id)["status"] == "error"
        assert "SECRET_TOKEN_from_worker" not in str(worker.store.events(task_id))
    finally:
        worker.stop()
