"""Офлайн-проверка маршрутов панели и восстановления журнала."""

import asyncio
import json
import sqlite3
import threading
import time

import pytest
from fastapi.testclient import TestClient

from agentos.agent.engine import ApprovalPending
from agentos.core.config import Config
from agentos.core.paths import ProjectPathError, to_wsl_path
from agentos.core.router import ChatResult, OllamaTimeout, OllamaUnavailable
from agentos.panel.app import create_app
from agentos.panel.schemas import ApprovalDecision, NewTask
from agentos.panel.worker import PanelWorker
from agentos.tools.sandbox import ExecResult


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

    # T19.6: один блок потока может нести несколько сообщений SSE; берём первое.
    event = asyncio.run(first_event()).split("\n\n", 1)[0]
    payload = json.loads(event.split("data: ", 1)[1])
    assert json.loads(payload["payload"])["status"] == "queued"


def test_approval_is_bound_to_one_action_and_rejection(tmp_path):
    worker = PanelWorker(FakeRouter(), tmp_path / "data")
    task_id = worker.store.create("задача")
    worker.store.transition(task_id, "running")
    worker.cancel_events[task_id] = threading.Event()
    with pytest.raises(ApprovalPending):
        worker._confirm(task_id, "run_command", {"cmd": "false"})
    approval = worker.approvals(task_id)[0]
    assert approval["arguments"] == {"cmd": "false"}
    assert not worker.decide(task_id, ApprovalDecision(approval_id="wrong", approved=True))
    assert worker.decide(task_id, ApprovalDecision(approval_id=approval["approval_id"], approved=False))
    worker.store.transition(task_id, "running")
    assert worker._confirm(task_id, "run_command", {"cmd": "false"}) is False
    with pytest.raises(ApprovalPending):
        worker._confirm(task_id, "run_command", {"cmd": "true"})
    replacement = worker.approvals(task_id)[0]
    assert replacement["arguments"] == {"cmd": "true"}
    assert not worker.decide(task_id, ApprovalDecision(approval_id=approval["approval_id"], approved=True))
    assert worker.decide(task_id, ApprovalDecision(approval_id=replacement["approval_id"], approved=True))
    worker.store.transition(task_id, "running")
    assert worker._confirm(task_id, "run_command", {"cmd": "true"}) is True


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

    monkeypatch.setattr("agentos.panel.worker.TaskService.run", broken_run)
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


def test_unknown_worker_exception_retains_action_and_keeps_queue(tmp_path, monkeypatch):
    worker = PanelWorker(FakeRouter(), tmp_path)
    first = worker.add(NewTask(request="первый"))
    second = worker.add(NewTask(request="второй"))

    class UnknownAdapterError(Exception):
        pass

    def run(self, **kwargs):
        task = kwargs["resume"]
        if task == first:
            worker.store.begin_action(task, {"stage": "tool"})
            raise UnknownAdapterError("synthetic-secret")
        worker.store.transition(task, "done")

    monkeypatch.setattr("agentos.panel.worker.TaskService.run", run)
    worker.start()
    try:
        for _ in range(200):
            if worker.store.task(second)["status"] == "done":
                break
            time.sleep(.01)
        assert worker.store.task(second)["status"] == "done"
        assert worker.store.task(first)["status"] == "interrupted"
        with worker.store.connection() as db:
            assert db.execute("SELECT status FROM actions WHERE task_id=?", (first,)).fetchone()[0] == "unknown"
        assert "synthetic-secret" not in str(worker.store.events(first))
    finally:
        worker.stop()


def test_windows_path_and_allowlist_preflight(tmp_path, monkeypatch):
    monkeypatch.setattr("agentos.core.paths.Path.is_mount", lambda self: True)
    assert str(to_wsl_path(r"D:\test_agent\1")) == "/mnt/d/test_agent/1"
    with pytest.raises(ProjectPathError):
        to_wsl_path(r"D:\test_agent\..\escape")
    with pytest.raises(ProjectPathError, match="не подключён"), monkeypatch.context() as temporary:
        temporary.setattr("agentos.core.paths.Path.is_mount", lambda self: False)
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

    monkeypatch.setattr("agentos.panel.routes_tasks.to_wsl_path", fake_path)
    monkeypatch.setattr("agentos.projects.project.to_wsl_path", fake_path)
    monkeypatch.setattr("agentos.panel.routes_tasks.to_windows_path", lambda path: r"D:\test_agent\1" if path == project_folder else r"D:\test_agent")
    monkeypatch.setattr("agentos.projects.project.to_windows_path", lambda path: r"D:\test_agent\1" if path == project_folder else r"D:\test_agent")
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
    mirror = created.json()["id"]
    second = parent / "direct"
    second.mkdir()
    with app.state.worker.store.connection() as db:
        db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)",
                   ("direct", "direct", r"D:\test_agent\direct", str(second), "direct", "confidential", "now"))

    def both_paths(value, **kwargs):
        if value == r"D:\test_agent\direct":
            return second
        return fake_path(value, **kwargs)

    monkeypatch.setattr("agentos.projects.project.to_wsl_path", both_paths)
    posted = client.post("/tasks", headers=headers, json={"request": "проверка", "project_id": "direct"})
    assert posted.status_code == 200
    second.rmdir()
    assert client.post("/tasks", headers=headers,
                       json={"request": "проверка", "project_id": "direct"}).status_code == 400
    assert not second.exists()
    assert client.post("/tasks", headers=headers,
                       json={"request": "проверка", "project_id": mirror}).status_code == 200
    assert client.get("/fs/check", params={"path": r"D:\test_agent\..\escape"}, headers=headers).status_code == 400


def test_picker_unavailable_has_manual_fallback(tmp_path, monkeypatch):
    app = create_app(FakeRouter(), tmp_path / "data", token="test-token")
    client = TestClient(app)
    def missing(*args, **kwargs):
        raise FileNotFoundError("powershell.exe")
    monkeypatch.setattr("agentos.panel.routes_tasks.subprocess.run", missing)
    response = client.post("/fs/select-windows", headers={"Authorization": "Bearer test-token", "Host": "localhost"})
    assert response.status_code == 503
    assert "введите путь вручную" in response.json()["detail"]


def test_status_checks_only_local_ollama(tmp_path, monkeypatch):
    app = create_app(FakeRouter(), tmp_path / "data", token="test-token")
    client = TestClient(app)
    calls = []

    def local_get(url, timeout, trust_env):
        calls.append((url, timeout, trust_env))
        return type("Response", (), {"raise_for_status": lambda self: None})()

    monkeypatch.setattr("agentos.panel.routes_tasks.httpx.get", local_get)
    result = client.get("/status", headers={"Authorization": "Bearer test-token", "Host": "localhost"})
    assert result.json() == {"backend": "ok", "ollama": "доступна"}
    assert calls == [("http://localhost:11434/api/tags", 2, False)]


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
    app.state.worker.store.transition(first, "running")
    action = app.state.worker.store.begin_action(first, {"stage": "tool", "step": 2,
                                                        "tool": "write_file", "arguments": {"content": "private"}})
    detail = client.get(f"/tasks/{first}", headers=headers).json()
    assert detail["current_action"] == {"stage": "tool", "step": 2, "tool": "write_file"}
    assert "private" not in str(detail)
    app.state.worker.store.finish_action(action, {"ok": True})
    assert client.get(f"/tasks/{first}", headers=headers).json()["current_action"] is None


def test_queue_reports_other_project_approval_then_continues(tmp_path, monkeypatch):
    app = create_app(FakeRouter(), tmp_path, token="test-token")
    worker = app.state.worker
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-token", "Host": "localhost"}
    first = worker.add(NewTask(request="старое задание"))
    second = worker.add(NewTask(request="следующее задание"))
    assert client.get("/worker", headers={"Host": "localhost"}).status_code == 401
    assert client.get(f"/tasks/{second}", headers=headers).json()["queue"]["reason"] == "stopped"
    executed = []

    def run(self, **options):
        task = options["resume"]
        if task == first:
            action = worker.store.begin_action(task, {"stage": "tool", "tool": "write_file"})
            try:
                approved = options["confirm"]("write_file", {"path": "out.py", "content": "x=1"})
            except ApprovalPending:
                return
            worker.store.finish_action(action, {"ok": approved})
            if approved:
                executed.append(task)
        worker.store.transition(task, "done")

    monkeypatch.setattr("agentos.panel.worker.TaskService.run", run)
    worker.start()
    try:
        for _ in range(100):
            if worker.approvals(first):
                break
            time.sleep(.01)
        approval = worker.approvals(first)[0]
        with worker.store.connection() as db:
            db.execute("UPDATE approvals SET created='2000-01-01' WHERE task_id=?", (first,))
        for _ in range(200):
            if worker.store.task(second)["status"] == "done":
                break
            time.sleep(.01)
        waiting = client.get(f"/tasks/{first}", headers=headers).json()
        assert waiting["status"] == "awaiting_approval"
        assert waiting["approvals"][0]["approval_id"] == approval["approval_id"]
        assert worker.store.task(second)["status"] == "done"
        assert not executed
        assert waiting["approvals"][0]["reapprove_in_s"] == 0
        # Запрос старше 24 часов: разрешение не принимается, задача спрашивает заново.
        response = client.post(f"/tasks/{first}/approve", headers=headers,
                               json={"approval_id": approval["approval_id"], "approved": True})
        assert response.status_code == 409 and "24 часов" in response.json()["detail"]
        assert any(event["component"] == "approval_stale" for event in worker.store.events(first))
        for _ in range(200):
            fresh = worker.approvals(first)
            if fresh and fresh[0]["approval_id"] != approval["approval_id"]:
                break
            time.sleep(.01)
        assert not executed
        assert fresh[0]["age_s"] < 60 and fresh[0]["arguments"]["path"] == "out.py"
        assert worker.decide(first, ApprovalDecision(approval_id=fresh[0]["approval_id"], approved=True))
        for _ in range(200):
            if worker.store.task(first)["status"] == "done":
                break
            time.sleep(.01)
        assert executed == [first]
        assert worker.store.task(first)["status"] == "done"
    finally:
        worker.stop()


@pytest.mark.security
def test_approval_requires_repeat_after_files_change_or_24_hours(tmp_path):
    from agentos.panel.worker import ApprovalStale

    app = create_app(FakeRouter(), tmp_path / "data", token="test-token")
    worker = app.state.worker
    task = worker.add(NewTask(request="правка"))
    workspace = worker.data_dir / "projects" / task
    (workspace / "app.py").write_text("x = 1\n", encoding="utf-8")

    def ask(arguments):
        worker.store.transition(task, "running")
        with pytest.raises(ApprovalPending):
            worker._confirm(task, "run_command", arguments)
        return worker.approvals(task)[0]

    first = ask({"cmd": "pip install requests"})
    assert first["arguments"]["cmd"] == "pip install requests"
    assert first["arguments"]["workspace_revision"]
    assert first["age_s"] < 60 and first["reapprove_in_s"] > 23 * 3600
    (workspace / "app.py").write_text("x = 2  # изменено после запроса\n", encoding="utf-8")
    with pytest.raises(ApprovalStale) as stale:
        worker.decide(task, ApprovalDecision(approval_id=first["approval_id"], approved=True))
    assert stale.value.reason == "files_changed"
    assert worker.store.task(task)["status"] == "queued"
    assert worker.approvals(task) == []
    # Тот же запрос после изменения файлов — новое действие с новым отпечатком.
    second = ask({"cmd": "pip install requests"})
    assert second["approval_id"] != first["approval_id"]
    assert second["arguments"]["workspace_revision"] != first["arguments"]["workspace_revision"]
    with worker.store.connection() as db:
        db.execute("UPDATE approvals SET created=? WHERE id=?", ("2026-01-01T00:00:00+00:00", second["approval_id"]))
    with pytest.raises(ApprovalStale) as old:
        worker.decide(task, ApprovalDecision(approval_id=second["approval_id"], approved=True))
    assert old.value.reason == "age"
    third = ask({"cmd": "pip install requests"})
    assert worker.decide(task, ApprovalDecision(approval_id=third["approval_id"], approved=True))
    worker.store.transition(task, "running")
    assert worker._confirm(task, "run_command", {"cmd": "pip install requests"}) is True
    # Отклонение принимается и для устаревшего запроса.
    fourth = ask({"cmd": "rm -rf build"})
    (workspace / "app.py").write_text("x = 3\n", encoding="utf-8")
    assert worker.decide(task, ApprovalDecision(approval_id=fourth["approval_id"], approved=False))


def test_post_rejects_stopped_worker_instead_of_silently_queuing(tmp_path):
    app = create_app(FakeRouter(), tmp_path, token="test-token")
    worker = app.state.worker
    worker.thread = threading.Thread()
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-token", "Host": "localhost"}
    assert client.get("/worker", headers=headers).json()["alive"] is False
    assert client.post("/tasks", headers=headers, json={"request": "тест"}).status_code == 503
    assert client.get("/tasks", headers=headers).json() == []


def test_worker_retries_sqlite_operational_error(tmp_path, monkeypatch):
    worker = PanelWorker(FakeRouter(), tmp_path)
    task = worker.add(NewTask(request="очередь переживает SQLite"))
    claimed = worker.store.claim_next
    retry = threading.Event()

    def claim(**options):
        if not retry.is_set():
            raise sqlite3.OperationalError("database is locked")
        return claimed(**options)

    def run(self, **options):
        worker.store.transition(options["resume"], "done")

    monkeypatch.setattr(worker.store, "claim_next", claim)
    monkeypatch.setattr("agentos.panel.worker.TaskService.run", run)
    worker.start()
    try:
        for _ in range(100):
            if worker.health()["state"] == "sqlite_retry":
                break
            time.sleep(.01)
        assert worker.health()["state"] == "sqlite_retry"
        assert worker.queue_status(worker.store.task(task))["reason"] == "sqlite_retry"
        retry.set()
        for _ in range(200):
            if worker.store.task(task)["status"] == "done":
                break
            time.sleep(.01)
        assert worker.store.task(task)["status"] == "done"
        assert worker.health()["alive"]
    finally:
        worker.stop()


@pytest.mark.parametrize("model_error", [OllamaUnavailable, OllamaTimeout])
def test_plan_error_settles_action_and_ui_reason(tmp_path, model_error):
    class BrokenModel(FakeRouter):
        def chat(self, *_args, **_kwargs):
            raise model_error("synthetic-private-text")

    app = create_app(BrokenModel(), tmp_path, token="test-token")
    headers = {"Authorization": "Bearer test-token", "Host": "localhost"}
    with TestClient(app) as client:
        task = client.post("/tasks", headers=headers, json={"request": "тест"}).json()["id"]
        for _ in range(120):
            detail = client.get(f"/tasks/{task}", headers=headers).json()
            if detail["status"] == "error":
                break
            time.sleep(.01)
        assert detail["status"] == "error"
        assert detail["current_action"] is None
        assert detail["error_type"] == model_error.__name__
        with app.state.worker.store.connection() as db:
            assert db.execute("SELECT status FROM actions WHERE task_id=?", (task,)).fetchone()[0] == "finished"
        journal = client.get(f"/tasks/{task}/journal", headers=headers).text
        assert "synthetic-private-text" not in journal


@pytest.mark.security
def test_direct_task_writes_safe_template_visible_through_api(tmp_path, monkeypatch):
    drive = tmp_path / "allowed"
    source = drive / "project"
    source.mkdir(parents=True)

    class ScriptedModel(FakeRouter):
        def chat(self, _role, messages, **_kwargs):
            assert ".env.example" in messages[0]["content"]
            calls = [{"function": {"name": name, "arguments": args}} for name, args in (
                ("write_file", {"path": ".env", "content": "CHANNEL_URL="}),
                ("write_file", {"path": "config.example.yaml", "content": 'channel_url: ""\\n'}),
                ("finish", {"summary": "готово", "success": True}),
            )]
            return ChatResult("coder", "fake", "план", raw={"message": {
                "role": "assistant", "content": "готово", "tool_calls": calls}})

    def run(executor, _cmd, _timeout):
        assert executor.ws.root == source
        assert executor.read_only_workspace
        return ExecResult(0, "", "")

    monkeypatch.setattr("agentos.tools.sandbox.DockerExecutor.run", run)
    monkeypatch.setattr("agentos.agent.critic.review_step", lambda *args, **kwargs: type("Verdict", (), {
        "passed": True, "issues": []})())
    monkeypatch.setattr("agentos.projects.project.to_wsl_path", lambda path, **_: source if path.endswith("project") else drive)
    monkeypatch.setattr("agentos.projects.project.to_windows_path", lambda path: "D:\\\\allowed\\\\project" if path == source else "D:\\\\allowed")
    app = create_app(ScriptedModel(), tmp_path / "data", token="test-token")
    app.state.worker.projects.allow_root(r"D:\allowed")
    headers = {"Authorization": "Bearer test-token", "Host": "localhost"}
    with TestClient(app) as client:
        project = client.post("/projects", headers=headers, json={
            "path": r"D:\allowed\project", "name": "direct", "mode": "direct",
        }).json()["id"]
        task = client.post("/tasks", headers=headers, json={
            "request": "Сделай .env для ссылки", "project_id": project, "verify": "true",
            "autonomy": "autonomous-in-sandbox",
        }).json()["id"]
        for _ in range(180):
            detail = client.get(f"/tasks/{task}", headers=headers).json()
            if detail["status"] == "done":
                break
            time.sleep(.01)
        assert detail["status"] == "done"
        files = client.get(f"/projects/{project}/files", headers=headers).json()["entries"]
        assert "config.example.yaml" in files
        assert (source / "config.example.yaml").is_file()
        assert not (source / ".env").exists()
        diff = client.get(f"/tasks/{task}/changes", headers=headers).json()
        assert "config.example.yaml" in diff["diff"]
        assert diff["report"] is None


def test_panel_uses_text_insertion_for_untrusted_content():
    from pathlib import Path
    static = Path(__file__).parents[1] / "agentos" / "panel" / "static"
    markup = (Path(__file__).parents[1] / "agentos" / "panel" / "panel.html").read_text(encoding="utf-8")
    scripts = {path.name: path.read_text(encoding="utf-8") for path in static.glob("*.js")}
    assert "innerHTML" not in markup
    assert not [name for name, text in scripts.items() if "innerHTML" in text]
    assert "event.task_id !== taskId" in scripts["panel.js"]
    assert "node.textContent = String(value)" in scripts["panel.js"]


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
                   ("project", "project", "D:\\test", str(root), "mirror", "confidential", "now"))
    task_id = app.state.worker.store.create("задача", project_id="project")
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-token", "Host": "localhost"}
    response = client.get("/projects/project/files", headers=headers).json()
    assert response["entries"] == ["main.py"]
    for path in (".env", "link.txt", "../outside.txt"):
        assert client.get("/projects/project/files", params={"path": path}, headers=headers).status_code == 400
    assert client.get(f"/tasks/{task_id}", headers=headers).json()["report"] is None


def test_cancel_while_waiting_for_approval(tmp_path):
    worker = PanelWorker(FakeRouter(), tmp_path)
    task = worker.add(NewTask(request="отмена подтверждения"))
    worker.store.transition(task, "running")
    worker.cancel_events[task] = threading.Event()
    with pytest.raises(ApprovalPending):
        worker._confirm(task, "run_command", {"cmd": "false"})
    assert worker.approvals(task)
    worker.cancel(task)
    worker._settle(task, worker.cancel_events[task], None)
    assert worker.approvals(task) == []
    assert worker.store.task(task)["status"] == "cancelled"


def test_code_options_and_task_specific_report(tmp_path, monkeypatch):
    from agentos.tools import Snapshots, Workspace

    app = create_app(FakeRouter(), tmp_path / "data", token="test-token")
    worker = app.state.worker
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-token", "Host": "localhost"}
    request = {"request": "<script>alert(1)</script>", "stack": "node", "verify": "npm test",
               "max_steps": 4, "timeout_s": 60, "autonomy": "ask-always"}
    assert client.post("/tasks", headers=headers, json={**request, "role": "fast"}).status_code == 400
    first = client.post("/tasks", headers=headers, json=request).json()["id"]
    assert worker.store.claim_next() is None
    assert client.get("/tasks", headers=headers, params={"status": "done"}).json() == []
    observed = {}

    def run(self, **options):
        observed.update(options)
        ws = Workspace(options["workspace"])
        report = ws.root / "REPORT.md"
        report.write_text("ранний отчёт", encoding="utf-8")
        snapshots = Snapshots(ws, self.root / "runs" / first / "snapshots.git")
        snapshots.ensure_repo(capture_baseline=True)
        report.write_text("отчёт этой задачи", encoding="utf-8")
        snapshots.snapshot("работа")
        report.write_text("отчёт более новой задачи", encoding="utf-8")
        worker.store.transition(first, "done")

    monkeypatch.setattr("agentos.panel.worker.TaskService.run", run)
    worker.start()
    try:
        for _ in range(200):
            if worker.store.task(first)["status"] == "done":
                break
            time.sleep(.01)
        assert worker.store.task(first)["status"] == "done"
    finally:
        worker.stop()
    for field in ("max_steps", "timeout_s", "verify", "autonomy"):
        assert observed[field] == request[field]
    assert observed["sandbox_image"] == "agentos-sandbox:node"
    result = client.get(f"/tasks/{first}/changes", headers=headers).json()
    assert result["report"] == "отчёт этой задачи"
    assert "+отчёт этой задачи" in result["diff"]
    assert "отчёт более новой задачи" not in str(result)
    assert client.get(f"/tasks/{first}/changes", headers={"Host": "localhost"}).status_code == 401
