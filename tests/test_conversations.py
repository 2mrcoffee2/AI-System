"""Диалоги, проектная память и сохраняемые подтверждения без внешних сервисов."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from agentos.agent.engine import ApprovalPending, TaskService, approval_required
from agentos.core.config import Config
from agentos.core.conversations import History
from agentos.core.memory import ProjectMemory
from agentos.core.router import ChatResult
from agentos.core.state import SCHEMA_VERSION, Store
from agentos.panel.app import create_app
from agentos.panel.schemas import ApprovalDecision, NewTask
from agentos.panel.worker import PanelWorker
from agentos.tools import DockerExecutor, Workspace
from agentos.tools.sandbox import ExecResult


class Router:
    cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}}})


def project(store, root, identifier="p"):
    root.mkdir(exist_ok=True)
    with store.connection() as db:
        db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)",
                   (identifier, identifier, "D:/" + identifier, str(root), "mirror", "confidential", store.now()))


def test_migration_adds_chats_without_converting_task_logs(tmp_path):
    store = Store(tmp_path / "state.sqlite")
    task = store.create("старая задача")
    store.save_checkpoint(task, 7, [{"role": "tool", "tool_name": "write_file", "content": "готово"}])
    with store.connection() as db:
        db.execute("ALTER TABLE tasks DROP COLUMN chat_id")
        db.execute("ALTER TABLE tasks DROP COLUMN archived")
        for table in ("telegram_updates", "telegram_bindings", "messages", "continuations", "approvals",
                      "project_memory", "project_preferences", "chats"):
            db.execute("DROP TABLE " + table)
        db.execute("PRAGMA user_version=10")
    reopened = Store(store.path)
    assert reopened.task(task)["chat_id"] is None
    assert reopened.load_checkpoint(task)[0] == 7
    with reopened.connection() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert db.execute("SELECT count(*) FROM chats").fetchone()[0] == 0


@pytest.mark.security
def test_chat_project_kind_ownership_and_auth(tmp_path):
    app = create_app(Router(), tmp_path / "data", token="test")
    worker, headers = app.state.worker, {"Host": "localhost", "Authorization": "Bearer test"}
    project(worker.store, tmp_path / "p")
    project(worker.store, tmp_path / "q", "q")
    client = TestClient(app)
    assert client.get("/chats", headers={"Host": "localhost"}).status_code == 401
    chat = client.post("/chats", headers=headers, json={"project_id": "p", "title": "<script>alert(1)</script>"}).json()
    worker.store.claim_next = lambda **_kwargs: None
    worker.thread = SimpleNamespace(is_alive=lambda: True)
    mismatch = client.post("/tasks", headers=headers, json={"project_id": "q", "chat_id": chat["id"], "request": "нет"})
    assert mismatch.status_code == 400
    assert client.get("/chats", headers=headers, params={"project_id": "q"}).json() == []
    task = client.post("/tasks", headers=headers, json={"project_id": "p", "chat_id": chat["id"], "request": "да"}).json()["id"]
    detail = client.get("/chats/" + chat["id"], headers=headers).json()
    assert detail["messages"][0]["task_id"] == task
    assert detail["messages"][0]["content"] == "да"
    assert client.patch("/chats/" + chat["id"], headers=headers, json={"title": "Архив", "archived": True}).status_code == 409
    assert client.delete("/tasks/" + task + "/queue", headers=headers).json()["status"] == "cancelled"
    assert client.delete("/tasks/" + task + "/history", headers=headers).json()["artifacts_retained"]
    assert client.get("/tasks", headers=headers, params={"project_id": "p"}).json() == []
    assert len(client.get("/tasks", headers=headers, params={"project_id": "p", "archived": True}).json()) == 1
    assert client.patch("/chats/" + chat["id"], headers=headers, json={"title": "Архив", "archived": True}).status_code == 200
    assert client.post("/chats/" + chat["id"] + "/messages", headers=headers,
                       json={"content": "нет", "role": "coder"}).status_code == 409


def test_queue_remove_races_claim_and_cannot_archive_running(tmp_path):
    worker = PanelWorker(Router(), tmp_path)
    task = worker.add(NewTask(request="гонка"))
    with ThreadPoolExecutor(2) as pool:
        remove = pool.submit(worker.store.transition, task, "cancelled", expected={"queued"})
        claim = pool.submit(worker.store.claim_next, panel_only=True)
        removed, claimed = remove.result(), claim.result()
    assert removed != bool(claimed)
    assert worker.store.task(task)["status"] == ("cancelled" if removed else "running")
    if claimed:
        app = create_app(Router(), tmp_path, token="test")
        response = TestClient(app).delete("/tasks/" + task + "/history",
                                          headers={"Host": "localhost", "Authorization": "Bearer test"})
        assert response.status_code == 409


@pytest.mark.security
def test_memory_isolated_deduplicated_opt_out_and_no_secrets(tmp_path):
    store = Store(tmp_path / "state.sqlite")
    project(store, tmp_path / "p")
    project(store, tmp_path / "q", "q")
    memory, history = ProjectMemory(store), History(store)
    chat = history.create("Чат", "p", memory_enabled=False)["id"]
    memory.toggle("p", True)
    identifier = memory.save("p", "Стек Python, соглашение snake_case")
    assert memory.save("p", "  Стек Python, соглашение snake_case ") == identifier
    assert memory.notes("q") == []
    assert memory.context("p", chat, "Python") == []
    with store.connection() as db:
        db.execute("UPDATE chats SET memory_enabled=1 WHERE id=?", (chat,))
    assert "Python" in memory.context("p", chat, "Python")[0]["content"]
    with pytest.raises(KeyError):
        memory.save("q", "чужая правка", identifier=identifier)
    for secret in ("password=abcdefghi", "-----BEGIN PRIVATE KEY-----", ".env", "thinking: hidden",
                   "123456789:" + "a" * 35):
        with pytest.raises(ValueError):
            memory.save("p", secret)
    memory.toggle("p", False)
    assert memory.context("p", chat, "Python") == []
    memory.delete("p", identifier)
    assert memory.notes("p") == []


def test_approval_survives_age_restart_and_changed_arguments(tmp_path):
    worker = PanelWorker(Router(), tmp_path)
    task = worker.add(NewTask(request="ожидание"))
    worker.store.transition(task, "running")
    with pytest.raises(ApprovalPending):
        worker._confirm(task, "run_command", {"cmd": "echo first"})
    approval = worker.approvals(task)[0]
    # 23 часа: без TTL запрос ждёт и после рестарта; повтор нужен только после 24 часов.
    with worker.store.connection() as db:
        db.execute("UPDATE approvals SET created=?",
                   ((datetime.now(UTC) - timedelta(hours=23)).isoformat(),))
    restarted = PanelWorker(Router(), tmp_path)
    assert restarted.store.recover(panel_only=True) == 0
    waiting = restarted.approvals(task)[0]
    assert waiting["approval_id"] == approval["approval_id"]
    assert 23 * 3600 - 60 < waiting["age_s"] and 0 < waiting["reapprove_in_s"] <= 3600
    assert restarted.decide(task, ApprovalDecision(approval_id=approval["approval_id"], approved=True))
    restarted.store.transition(task, "running")
    with pytest.raises(ApprovalPending):
        restarted._confirm(task, "run_command", {"cmd": "echo changed"})
    assert restarted.approvals(task)[0]["approval_id"] != approval["approval_id"]
    restarted.cancel(task)
    assert restarted.store.task(task)["status"] == "cancelled"
    assert not restarted.decide(task, ApprovalDecision(approval_id=approval["approval_id"], approved=True))


@pytest.mark.parametrize("approved", [True, False])
def test_engine_resumes_exact_tool_calls_without_replanning(tmp_path, monkeypatch, approved):
    from agentos.agent.critic import Verdict
    monkeypatch.setattr("agentos.agent.critic.review_step", lambda *_args, **_kwargs: Verdict.model_validate({"pass": True}))
    calls = [{"function": {"name": "write_file", "arguments": {"path": "safe.txt", "content": "safe"}}},
             {"function": {"name": "finish", "arguments": {"success": True, "summary": "готово"}}}]

    class Model(Router):
        count = 0
        def chat(self, *_args, **_kwargs):
            self.count += 1
            if self.count > 2:
                raise AssertionError("Модель не должна вызываться заново перед подтверждённым инструментом")
            message = {"role": "assistant", "content": "план" if self.count == 1 else "", "reasoning_content": "HIDDEN"}
            if self.count == 2:
                message["tool_calls"] = calls
            return ChatResult("coder", "fake", message["content"], raw={"message": message})

    class Executor:
        def __init__(self, _ws):
            pass
        def run(self, *_args):
            return ExecResult(0, "готово", "")

    model = Model()
    worker = PanelWorker(model, tmp_path / "data")
    task = worker.add(NewTask(request="создать", autonomy="ask-always"))
    service = TaskService(model, worker.data_dir)
    options = {"resume": task, "executor_factory": Executor, "verify": "true", "autonomy": "ask-always",
               "confirm": lambda name, args: worker._confirm(task, name, args), "use_memory": False}
    service.run(**options)
    assert service.store.task(task)["status"] == "awaiting_approval"
    assert not (worker.data_dir / "projects" / task / "safe.txt").exists()
    restarted = PanelWorker(model, worker.data_dir)
    restarted.store.recover(panel_only=True)
    decision = restarted.approvals(task)[0]
    assert restarted.decide(task, ApprovalDecision(approval_id=decision["approval_id"], approved=approved))
    options["confirm"] = lambda name, args: restarted._confirm(task, name, args)
    service.run(**options)
    assert service.store.task(task)["status"] == "done"
    assert (worker.data_dir / "projects" / task / "safe.txt").exists() == approved
    assert model.count == 2
    with service.store.connection() as db:
        saved = str([tuple(row) for row in db.execute("SELECT payload,result FROM actions")])
    assert "HIDDEN" not in saved


def test_autonomy_keeps_risky_actions_and_opaque_commands_confirmed(tmp_path):
    executor = DockerExecutor(Workspace(tmp_path / "work"), "agentos-sandbox:py")
    safe = ("write_file", "edit_file", "read_file", "list_dir")
    for name in safe:
        assert not approval_required(name, {}, executor, "autonomous-in-sandbox", None)
    for command in ("python -m pytest -q", "ruff check ."):
        assert not approval_required("run_command", {"cmd": command}, executor, "autonomous-in-sandbox", None)
    for command in ("pytest; rm -rf .", "pip install thing", "python arbitrary.py", "echo x"):
        assert approval_required("run_command", {"cmd": command}, executor, "autonomous-in-sandbox", None)
    assert approval_required("request_dependency", {}, executor, "autonomous-in-sandbox", None)
    assert approval_required("web_fetch", {}, executor, "autonomous-in-sandbox", None)


def test_preferences_never_returns_env_values(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "synthetic-sensitive-token")
    app = create_app(Router(), tmp_path, token="test")
    response = TestClient(app).get("/preferences", headers={"Host": "localhost", "Authorization": "Bearer test"})
    assert response.json()["secrets_configured"]["TELEGRAM_BOT_TOKEN"] is True
    assert response.json()["approval_expiry"] is None
    assert "synthetic-sensitive-token" not in response.text


@pytest.mark.security
@pytest.mark.parametrize("method,path,payload", [
    ("GET", "/preferences", None), ("GET", "/chats", None), ("POST", "/chats", {}),
    ("GET", "/chats/missing", None), ("PATCH", "/chats/missing", {"title": "x"}),
    ("POST", "/chats/missing/messages", {"content": "x"}),
    ("GET", "/projects/missing/memory", None), ("PUT", "/projects/missing/memory", {"enabled": True}),
    ("POST", "/projects/missing/memory", {"content": "x"}),
    ("PUT", "/projects/missing/memory/note", {"content": "x"}),
    ("DELETE", "/projects/missing/memory/note", None),
    ("DELETE", "/tasks/missing/queue", None), ("DELETE", "/tasks/missing/history", None),
])
def test_new_routes_require_owner_token(tmp_path, method, path, payload):
    client = TestClient(create_app(Router(), tmp_path, token="test"))
    assert client.request(method, path, json=payload, headers={"Host": "localhost"}).status_code == 401
    assert client.request(method, path, json=payload, headers={"Host": "evil", "Authorization": "Bearer test"}).status_code == 400


def test_memory_routes_edit_delete_and_project_preferences(tmp_path):
    app = create_app(Router(), tmp_path / "data", token="test")
    project(app.state.worker.store, tmp_path / "p")
    client, headers = TestClient(app), {"Host": "localhost", "Authorization": "Bearer test"}
    assert client.put("/projects/p/memory", json={"enabled": True}, headers=headers).status_code == 200
    identifier = client.post("/projects/p/memory", json={"content": "Стек Python"}, headers=headers).json()["id"]
    assert client.put("/projects/p/memory/" + identifier, json={"content": "Стек Python, pytest"}, headers=headers).status_code == 200
    notes = client.get("/projects/p/memory", headers=headers).json()
    assert notes["enabled"] and notes["notes"][0]["source"] == "user"
    assert notes["notes"][0]["created"] and notes["notes"][0]["updated"]
    assert client.delete("/projects/p/memory/" + identifier, headers=headers).status_code == 200
    assert client.get("/projects/p/memory", headers=headers).json()["notes"] == []


def test_local_chat_roundtrip_records_messages_not_reasoning(tmp_path):
    import time

    class Model(Router):
        def chat(self, role, messages, **_kwargs):
            assert role == "coder"
            assert messages[-1]["content"] == "Как дела?"
            return ChatResult(role, "fake", "Готов к работе", thinking="HIDDEN")

    app, headers = create_app(Model(), tmp_path, token="test"), {"Host": "localhost", "Authorization": "Bearer test"}
    with TestClient(app) as client:
        chat = client.post("/chats", json={"title": "Разговор"}, headers=headers).json()["id"]
        task = client.post("/chats/" + chat + "/messages", json={"content": "Как дела?", "role": "coder"}, headers=headers).json()["id"]
        for _ in range(100):
            result = client.get("/chats/" + chat, headers=headers).json()
            if len(result["messages"]) == 2:
                break
            time.sleep(.02)
        assert [row["role"] for row in result["messages"]] == ["user", "assistant"]
        assert result["messages"][1]["content"] == "Готов к работе"
        assert result["messages"][1]["task_id"] == task
        assert "HIDDEN" not in json.dumps(result)


def test_context_stops_at_own_turn_and_finished_tool_is_not_repeated(tmp_path):
    store = Store(tmp_path / "state.sqlite")
    history = History(store)
    chat = history.create("разговор")["id"]
    with store.connection() as db:
        first = store.insert_task(db, "first", "", None)
        history.attach(db, first, chat, None, "code", "first")
        second = store.insert_task(db, "second", "", None)
        history.attach(db, second, chat, None, "code", "second")
    assert history.context(chat, through_task=first) == [{"role": "user", "content": "first"}]

    service = TaskService(Router(), tmp_path / "run")
    task = service.store.create("продолжить")
    work = Workspace(service.root / "projects" / task)
    (work.root / "first.txt").write_text("already", encoding="utf-8")
    calls = [{"function": {"name": "write_file", "arguments": {"path": "first.txt", "content": "BAD"}}},
             {"function": {"name": "write_file", "arguments": {"path": "second.txt", "content": "safe"}}}]
    action = service.store.begin_action(task, {"stage": "tool", "tool": "write_file"})
    History(service.store).save_continuation(task, 0, [{"role": "user", "content": "продолжить"}], calls, action)
    service.store.finish_action(action, {"ok": True, "output": "done"})
    class Executor:
        def __init__(self, _ws):
            pass
    service.run(resume=task, executor_factory=Executor, max_steps=1, use_memory=False)
    assert (work.root / "first.txt").read_text() == "already"
    assert (work.root / "second.txt").read_text() == "safe"


def test_same_project_waiting_approval_blocks_only_its_project(tmp_path):
    worker = PanelWorker(Router(), tmp_path / "data")
    project(worker.store, tmp_path / "p")
    project(worker.store, tmp_path / "q", "q")
    first = worker.add(NewTask(request="первый", project_id="p"))
    second = worker.add(NewTask(request="второй", project_id="p"))
    third = worker.add(NewTask(request="третий", project_id="q"))
    worker.store.transition(first, "running")
    with pytest.raises(ApprovalPending):
        worker._confirm(first, "run_command", {"cmd": "echo x"})
    claimed = worker.store.claim_next(panel_only=True)
    assert claimed["id"] == third
    assert worker.store.task(second)["status"] == "queued"
