"""T19.6: индексы базы (миграция), ETag и gzip статики, SSE без опроса раз в 0.5 с, ленивый Three.js."""

import asyncio
import gzip
import re
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agentos.cli.perf import PANEL_QUERIES
from agentos.core.config import Config
from agentos.core.state import INDEXES, SCHEMA_VERSION, Store
from agentos.panel import app as panel
from agentos.panel import routes_tasks
from agentos.panel.app import create_app

STATIC = Path(panel.__file__).with_name("static")
HOST = {"Host": "localhost"}


def index_names(path):
    with sqlite3.connect(path) as db:
        return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='index'")}


def test_migration_from_schema_12_adds_indexes_and_keeps_data(tmp_path):
    path = tmp_path / "state.sqlite"
    old = Store(path)
    task = old.create("старая задача", project_id="p1")
    old.finish_action(old.begin_action(task, {"stage": "plan"}), {"plan": "x"})
    with sqlite3.connect(path) as db:
        for statement in INDEXES:
            db.execute("DROP INDEX " + re.search(r"EXISTS (\w+)", statement).group(1))
        db.execute("PRAGMA user_version=12")
    assert not {"actions_task", "tasks_project_created"} & index_names(path)
    migrated = Store(path)
    assert {"actions_task", "tasks_project_created", "tasks_status_created", "tasks_created",
            "project_audit_project"} <= index_names(path)
    with migrated.connection() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert migrated.task(task)["request"] == "старая задача"
    Store(path)  # повторное открытие — без ошибок


@pytest.mark.parametrize("name", list(PANEL_QUERIES))
def test_panel_queries_use_indexes(tmp_path, name):
    store = Store(tmp_path / "state.sqlite")
    sql = PANEL_QUERIES[name][0]
    with store.connection() as db:
        plan = " ".join(row["detail"] for row in db.execute("EXPLAIN QUERY PLAN " + sql, {"id": "x"}))
    assert "SCAN actions" not in plan and "SCAN tasks" not in plan, plan
    assert "USING INDEX" in plan or "USING COVERING INDEX" in plan, plan


@pytest.fixture
def client(tmp_path):
    cfg = Config.model_validate({"roles": {"coder": {"model": "x"}}})
    app = create_app(type("R", (), {"cfg": cfg})(), tmp_path / "data", token="t")
    return TestClient(app), app


@pytest.mark.parametrize("path", ["/", "/static/panel.js", "/static/panel.css"])
def test_static_etag_304_and_gzip(client, path):
    http, _ = client
    plain = http.get(path, headers={**HOST, "Accept-Encoding": "identity"})
    assert plain.status_code == 200 and "content-encoding" not in plain.headers
    etag = plain.headers["etag"]
    assert re.fullmatch(r'"[0-9a-f]{32}"', etag) and plain.headers["vary"] == "Accept-Encoding"
    assert plain.headers["cache-control"] == "no-cache" and plain.headers["x-content-type-options"] == "nosniff"
    packed = http.get(path, headers={**HOST, "Accept-Encoding": "gzip"})
    assert packed.headers["content-encoding"] == "gzip" and packed.headers["etag"] == etag
    assert packed.content == plain.content  # клиент распаковал: содержимое то же
    assert int(packed.headers["content-length"]) < len(plain.content)
    again = http.get(path, headers={**HOST, "If-None-Match": etag})
    assert again.status_code == 304 and again.content == b"" and again.headers["etag"] == etag
    assert http.get(path, headers={**HOST, "If-None-Match": '"other"'}).status_code == 200
    if path == "/":
        assert "default-src 'self'" in again.headers["content-security-policy"]


def test_etag_changes_with_file_and_static_whitelist_unchanged(tmp_path, monkeypatch, client):
    http, _ = client
    target = tmp_path / "static"
    target.mkdir()
    (target / "x.js").write_text("export const a = 1;\n", encoding="utf-8")
    monkeypatch.setattr(panel, "STATIC_DIR", target)
    first = http.get("/static/x.js", headers=HOST).headers["etag"]
    time.sleep(0.01)
    (target / "x.js").write_text("export const a = 2;\n", encoding="utf-8")
    assert http.get("/static/x.js", headers=HOST).headers["etag"] != first
    assert http.get("/static/x.js", headers={**HOST, "Accept-Encoding": "gzip"}).headers.get(
        "content-encoding") is None  # маленький файл не сжимается
    for bad in ("../panel.py", "x.py", "vendor/../../state.py"):
        assert http.get("/static/" + bad, headers=HOST).status_code == 404


def test_gzip_payload_is_valid():
    etag, raw, packed = panel._static_entry(STATIC / "panel.js")
    assert gzip.decompress(packed) == raw and etag.startswith('"')


class Connected:
    async def is_disconnected(self):
        return False


def sse_route(app):
    return next(route for route in app.routes if getattr(route, "path", None) == "/tasks/{task_id}/events")


def test_sse_delivers_in_process_event_quickly_and_in_pages(client):
    _, app = client
    store = app.state.worker.store
    task = store.create("sse")
    with store.connection() as db:
        for index in range(250):
            store._event(db, task, "bulk", {"i": index})

    async def scenario():
        response = await sse_route(app).endpoint(task, Connected(), after=0)
        chunks = response.body_iterator
        pages = [await chunks.__anext__() for _ in range(3)]
        started = time.perf_counter()
        with store.connection() as db:
            store._event(db, task, "fresh", {"x": 1})
        fresh = await chunks.__anext__()
        delay = time.perf_counter() - started
        await chunks.aclose()
        return pages, fresh, delay

    pages, fresh, delay = asyncio.run(scenario())
    counts = [page.count("event: update") for page in pages]
    assert counts == [100, 100, 51]  # 1 событие создания + 250 — тремя блоками подряд
    ids = [int(item) for page in pages for item in re.findall(r"^id: (\d+)$", page, re.MULTILINE)]
    assert ids == sorted(ids) and len(set(ids)) == 251
    assert '"component": "fresh"' in fresh and delay < 0.3


def test_sse_still_sees_writes_of_other_processes(client, monkeypatch):
    _, app = client
    store = app.state.worker.store
    task = store.create("sse")
    monkeypatch.setattr(store, "change_tick", lambda: 0)  # запись «чужого» процесса счётчик не меняет

    async def scenario():
        response = await sse_route(app).endpoint(task, Connected(), after=0)
        chunks = response.body_iterator
        await chunks.__anext__()
        with sqlite3.connect(store.path) as db:
            db.execute("INSERT INTO events(task_id,timestamp,component,payload) VALUES(?,?,?,?)",
                       (task, "now", "other", "{}"))
        started = time.perf_counter()
        chunk = await asyncio.wait_for(chunks.__anext__(), 3)
        await chunks.aclose()
        return chunk, time.perf_counter() - started

    chunk, delay = asyncio.run(scenario())
    assert '"component": "other"' in chunk and delay <= routes_tasks.SSE_FALLBACK_S + 0.3


def test_three_js_loaded_only_on_demand():
    for path in [*STATIC.glob("*.js"), STATIC.parent / "panel.html"]:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"^\s*import[^;(]*three", text, re.MULTILINE | re.IGNORECASE), path.name
        assert "vendor/three" not in text or "await import('./vendor/three.module.min.js')" in text, path.name
