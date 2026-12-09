"""Ресурсы и продолжение задачи, отложенной до решения человека."""

from threading import Event

import pytest

from agentos.agent.engine import ApprovalPending, TaskService
from agentos.panel.schemas import ApprovalDecision
from agentos.panel.worker import PanelWorker
from tests.test_panel_api import FakeRouter


def test_project_reservation_does_not_hold_worker_or_gpu(tmp_path, monkeypatch):
    worker = PanelWorker(FakeRouter(), tmp_path)
    monkeypatch.setattr(worker.store, "now", lambda: "2026-11-19T10:00:00+00:00")
    monkeypatch.setattr(worker, "_revision", lambda _: None)
    monkeypatch.setattr("agentos.panel.worker.age_seconds", lambda _: 0)
    a = worker.enqueue("Код", "", "one", "code", {})
    other = worker.enqueue("Кадр", "", "two", "image", {})
    same = worker.enqueue("Кадр", "", "one", "image", {})
    worker.store.transition(a, "running")

    def run(service, **kwargs):
        try:
            worker._confirm(a, "write_file", {"path": "main.py", "content": "x = 1"})
        except ApprovalPending:
            pass
        return a

    monkeypatch.setattr(TaskService, "_run", run)
    TaskService(worker.router, tmp_path).run(resume=a, confirm=worker._confirm)
    assert worker.store.task(a)["status"] == "awaiting_approval"
    with worker.gpu.idle_image_lock() as idle:
        assert idle
    with worker.gpu.model_work(), worker.gpu.idle_image_lock() as idle:
        assert not idle
    assert worker.store.claim_next(panel_only=True, prefer_group="comfyui")["id"] == other
    worker.store.transition(other, "done")
    assert worker.store.claim_next(panel_only=True) is None
    worker.health = lambda: {"state": "polling", "last_poll_at": None}
    assert worker.queue_status(worker.store.task(same))["reason"] == "approval"
    approval = worker.approvals(a)[0]
    assert worker.decide(a, ApprovalDecision(approval_id=approval["approval_id"], approved=True))
    assert worker.store.claim_next(panel_only=True, prefer_group="comfyui")["id"] == a
    assert worker._confirm(a, "write_file", {"path": "main.py", "content": "x = 1"})
    worker._settle(a, Event(), None)
    worker.store.transition(a, "done")
    assert worker.store.claim_next(panel_only=True)["id"] == same


def test_activity_api_reports_wait_reasons(tmp_path):
    from fastapi.testclient import TestClient

    from agentos.panel.app import create_app

    app = create_app(FakeRouter(), tmp_path, token="t")
    client = TestClient(app, headers={"Authorization": "Bearer t", "Host": "localhost"})
    worker = app.state.worker
    worker.health = lambda: {"state": "polling", "last_poll_at": None}
    a = worker.enqueue("Код", "", "one", "code", {})
    same = worker.enqueue("Кадр", "", "one", "image", {})
    other = worker.enqueue("Кадр", "", "two", "image", {})
    worker.store.transition(a, "running")
    worker.active_task_id = a

    def causes():
        data = client.get("/activity").json()
        return {row["id"]: row["waiting"]["code"] for row in data["queued"]}

    assert causes() == {same: "project_write", other: "worker"}
    with pytest.raises(ApprovalPending):
        worker._confirm(a, "run_command", {"cmd": "false"})
    assert causes() == {same: "approval", other: "worker"}
    assert client.get("/activity").json()["approvals"][0]["id"] == a
    worker.store.transition(other, "running")
    worker.media.event(other, "stage", {"stage": "gpu_wait", "reason": "GPU занят"})
    assert causes()[other] == "gpu"
    assert not client.get("/activity").json()["running"]
    assert client.get("/activity", headers={"Authorization": "invalid"}).status_code == 401
