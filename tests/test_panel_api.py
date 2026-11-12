"""Офлайн-проверка маршрутов панели и восстановления журнала."""

import asyncio
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from agentos.config import Config
from agentos.panel import ApprovalDecision, NewTask, PanelWorker, create_app
from agentos.paths import ProjectPathError, to_wsl_path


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


def test_windows_path_and_allowlist_preflight(tmp_path, monkeypatch):
    assert str(to_wsl_path(r"D:\test_agent\1")) == "/mnt/d/test_agent/1"
    with pytest.raises(ProjectPathError):
        to_wsl_path(r"D:\test_agent\..\escape")
    with pytest.raises(ProjectPathError, match="не подключён"), monkeypatch.context() as temporary:
        temporary.setattr("agentos.paths.Path.is_mount", lambda self: False)
        to_wsl_path(r"D:\test_agent\1")
    parent = tmp_path / "тест с пробелом"
    project_folder = parent / "1"
    project_folder.mkdir(parents=True)
    cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}}})
    router = type("Router", (), {"cfg": cfg})()
    app = create_app(router, tmp_path / "data", token="test-token")
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-token", "Host": "localhost"}

    def fake_path(value, **kwargs):
        if value == r"D:\test_agent\1":
            return project_folder
        if value == r"D:\test_agent":
            return parent
        raise ProjectPathError("Недопустимый путь")

    monkeypatch.setattr("agentos.panel.to_wsl_path", fake_path)
    monkeypatch.setattr("agentos.project.to_wsl_path", fake_path)
    monkeypatch.setattr("agentos.panel.to_windows_path", lambda path: r"D:\test_agent\1" if path == project_folder else r"D:\test_agent")
    monkeypatch.setattr("agentos.project.to_windows_path", lambda path: r"D:\test_agent\1" if path == project_folder else r"D:\test_agent")
    check = client.get("/fs/check", params={"path": r"D:\test_agent\1"}, headers=headers)
    assert check.json()["allowed"] is False
    assert check.json()["exists"] is True
    assert "agentos project allow" in check.json()["allow_command"]
    denied = client.post("/projects", headers=headers, json={"path": r"D:\test_agent\1", "name": "тест"})
    assert denied.status_code == 400
    app.state.worker.projects.allow_root(r"D:\test_agent")
    assert client.get("/fs/check", params={"path": r"D:\test_agent\1"}, headers=headers).json()["allowed"] is True
    created = client.post("/projects", headers=headers,
                          json={"path": r"D:\test_agent\1", "name": "тест", "mode": "mirror"})
    assert created.status_code == 200
    assert created.json()["mode_sync"] == "mirror"
    assert created.json()["wsl_path"] != str(project_folder)
    assert client.get("/fs/check", params={"path": r"D:\test_agent\..\escape"}, headers=headers).status_code == 400


def test_picker_unavailable_has_manual_fallback(tmp_path, monkeypatch):
    app = create_app(FakeRouter(), tmp_path / "data", token="test-token")
    client = TestClient(app)
    def missing(*args, **kwargs):
        raise FileNotFoundError("powershell.exe")
    monkeypatch.setattr("agentos.panel.subprocess.run", missing)
    response = client.post("/fs/select-windows", headers={"Authorization": "Bearer test-token", "Host": "localhost"})
    assert response.status_code == 503
    assert "введите путь вручную" in response.json()["detail"]


def test_status_checks_only_local_ollama(tmp_path, monkeypatch):
    app = create_app(FakeRouter(), tmp_path / "data", token="test-token")
    client = TestClient(app)
    calls = []

    def local_get(url, timeout):
        calls.append((url, timeout))
        return type("Response", (), {"raise_for_status": lambda self: None})()

    monkeypatch.setattr("agentos.panel.httpx.get", local_get)
    result = client.get("/status", headers={"Authorization": "Bearer test-token", "Host": "localhost"})
    assert result.json() == {"backend": "ok", "ollama": "доступна"}
    assert calls == [("http://localhost:11434/api/tags", 2)]


def test_task_list_and_events_stay_with_project(tmp_path):
    app = create_app(FakeRouter(), tmp_path / "data", token="test-token")
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-token", "Host": "localhost"}
    with app.state.worker.store.connection() as db:
        for project_id in ("a", "b"):
            root = tmp_path / project_id
            root.mkdir()
            db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)",
                       (project_id, project_id, project_id, str(root), "mirror", "confidential", "now"))
    first = app.state.worker.store.create("первый", project_id="a")
    second = app.state.worker.store.create("второй", project_id="b")
    loose = app.state.worker.store.create("без проекта")
    assert [row["id"] for row in client.get("/tasks", params={"project_id": "a"}, headers=headers).json()] == [first]
    assert [row["id"] for row in client.get("/tasks", params={"unassigned": "true"}, headers=headers).json()] == [loose]
    events = app.state.worker.store.events(first)
    assert [row["task_id"] for row in events] == [first]
    assert events[0]["sequence"] < app.state.worker.store.events(second)[0]["sequence"]
    action = app.state.worker.store.begin_action(first, {"stage": "tool", "step": 2,
                                                        "tool": "write_file", "arguments": {"content": "private"}})
    detail = client.get(f"/tasks/{first}", headers=headers).json()
    assert detail["current_action"] == {"stage": "tool", "step": 2, "tool": "write_file"}
    assert "private" not in str(detail)
    app.state.worker.store.finish_action(action, {"ok": True})
    assert client.get(f"/tasks/{first}", headers=headers).json()["current_action"] is None


def test_panel_uses_text_insertion_for_untrusted_content():
    from pathlib import Path
    markup = (Path(__file__).parents[1] / "agentos" / "panel.html").read_text(encoding="utf-8")
    assert "innerHTML" not in markup
    assert "event.task_id !== id" in markup
    assert "row.textContent" in markup


@pytest.mark.parametrize("final", ["running", "done", "error", "interrupted", "cancelled"])
def test_panel_reports_actual_task_states(tmp_path, final):
    app = create_app(FakeRouter(), tmp_path / "data", token="test-token")
    client = TestClient(app)
    task_id = app.state.worker.store.create("задача")
    if final != "cancelled":
        app.state.worker.store.transition(task_id, "running")
    if final not in {"running", "cancelled"}:
        app.state.worker.store.transition(task_id, final)
    if final == "cancelled":
        app.state.worker.store.transition(task_id, "cancelled")
    headers = {"Authorization": "Bearer test-token", "Host": "localhost"}
    assert client.get(f"/tasks/{task_id}", headers=headers).json()["status"] == final


@pytest.mark.security
def test_panel_files_and_report_do_not_follow_secret_links(tmp_path):
    root = tmp_path / "проект с пробелом"
    root.mkdir()
    (root / "main.py").write_text("value = 1\n", encoding="utf-8")
    (root / ".env").write_text("SECRET_TOKEN", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("SECRET_TOKEN", encoding="utf-8")
    (root / "link.txt").symlink_to(outside)
    (root / "REPORT.md").symlink_to(outside)
    app = create_app(FakeRouter(), tmp_path / "data", token="test-token")
    with app.state.worker.store.connection() as db:
        db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)",
                   ("project", "project", "D:\\test", str(root), "direct", "confidential", "now"))
    task_id = app.state.worker.store.create("задача", project_id="project")
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-token", "Host": "localhost"}
    response = client.get("/projects/project/files", headers=headers).json()
    assert response["entries"] == ["main.py"]
    for path in (".env", "link.txt", "../outside.txt"):
        assert client.get("/projects/project/files", params={"path": path}, headers=headers).status_code == 400
    assert client.get(f"/tasks/{task_id}", headers=headers).json()["report"] is None
