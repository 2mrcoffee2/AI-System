import pytest

from agentos.core.state import SCHEMA_VERSION, Store


def test_recovery_preserves_unknown_action(tmp_path):
    path = tmp_path / 'state.sqlite'
    store = Store(path)
    task = store.create('Запрос')
    store.transition(task, 'running')
    action = store.begin_action(task, {'tool': 'write_file'})
    with store.connection() as db:
        db.execute("UPDATE tasks SET owner_pid=?, owner_start=? WHERE id=?", (99999999, "stale", task))
    restarted = Store(path)
    assert restarted.recover() == 1
    assert restarted.recover() == 0
    with restarted.connection() as db:
        assert db.execute('SELECT status FROM actions WHERE id=?', (action,)).fetchone()[0] == 'unknown'
    with pytest.raises(ValueError):
        restarted.finish_action(action, {})
    events = restarted.events(task)
    assert len(events) == 4
    assert len(restarted.events(task, after=events[-2]['sequence'])) == 1

def test_finished_action_survives_restart(tmp_path):
    store = Store(tmp_path / 'state.sqlite')
    task = store.create('Запрос')
    action = store.begin_action(task, {'tool': 'read_file'})
    store.finish_action(action, {'ok': True})
    assert Store(store.path).recover() == 0
    with pytest.raises(ValueError):
        store.finish_action(action, {})


@pytest.mark.parametrize("old_version", [0, 2, 4, 5, 8, 9])
def test_migration_preserves_old_task(tmp_path, old_version):
    path = tmp_path / "state.sqlite"
    old = Store(path)
    task_id = old.create("исходная задача")
    old.save_checkpoint(task_id, 3, [{"role": "tool", "tool_name": "write_file", "content": "готово"}])
    action_id = old.begin_action(task_id, {"tool": "write_file"})
    old.finish_action(action_id, {"ok": True})
    events_before = old.events(task_id)
    with old.connection() as db:
        db.execute("DROP TABLE steps")
        db.execute("DROP TABLE summaries")
        db.execute("DROP TABLE recipes")
        db.execute("DROP TABLE generated_usage")
        db.execute("ALTER TABLE tasks DROP COLUMN kind")
        db.execute(f"PRAGMA user_version={old_version}")
    migrated = Store(path)
    assert migrated.task(task_id)["request"] == "исходная задача"
    assert migrated.load_checkpoint(task_id)[0] == 3
    assert migrated.load_checkpoint(task_id)[1][0]["tool_name"] == "write_file"
    assert migrated.events(task_id) == events_before
    with migrated.connection() as db:
        assert db.execute("SELECT status FROM actions WHERE id=?", (action_id,)).fetchone()[0] == "finished"
    migrated.save_step(task_id, "step-1", "done", {"files": ["a.py"]})
    migrated.save_summary(task_id, "сводка")
    migrated.save_recipe("python-cli", "рецепт")
    with migrated.connection() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert migrated.task(task_id)["kind"] == "code"
    assert migrated.recipes()[0]["name"] == "python-cli"


def test_newer_schema_is_not_silently_downgraded(tmp_path):
    from agentos.core.state import SCHEMA_VERSION
    path = tmp_path / "future.sqlite"
    store = Store(path)
    task = store.create("future data")
    with store.connection() as db:
        db.execute(f"PRAGMA user_version={SCHEMA_VERSION + 1}")
    with pytest.raises(ValueError, match="новой версией"):
        Store(path)
    with store.connection() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION + 1
        assert db.execute("SELECT request FROM tasks WHERE id=?", (task,)).fetchone()[0] == "future data"


def test_migration_failure_is_atomic(tmp_path, monkeypatch):
    import sqlite3
    from contextlib import contextmanager

    path = tmp_path / "old.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE tasks(id TEXT PRIMARY KEY, request TEXT NOT NULL, "
                   "criteria TEXT NOT NULL, status TEXT NOT NULL, created TEXT NOT NULL)")
        db.execute("INSERT INTO tasks VALUES('old', 'сохранить задачу', '', 'queued', 'now')")
    connection = Store.connection

    class FailingMigration:
        def __init__(self, db):
            self.db = db

        def __getattr__(self, name):
            return getattr(self.db, name)

        def execute(self, statement, *args):
            if statement == "ALTER TABLE tasks ADD COLUMN owner_start TEXT":
                raise sqlite3.OperationalError("synthetic migration failure")
            return self.db.execute(statement, *args)

    @contextmanager
    def fail_after_first_alter(store):
        with connection(store) as db:
            yield FailingMigration(db)

    with monkeypatch.context() as patch:
        patch.setattr(Store, "connection", fail_after_first_alter)
        with pytest.raises(sqlite3.OperationalError, match="synthetic"):
            Store(path)
    with sqlite3.connect(path) as db:
        assert [row[1] for row in db.execute("PRAGMA table_info(tasks)")] == [
            "id", "request", "criteria", "status", "created"]
        assert db.execute("SELECT name FROM sqlite_master WHERE name='events'").fetchone() is None
        assert db.execute("PRAGMA user_version").fetchone()[0] == 0
        assert db.execute("SELECT request FROM tasks WHERE id='old'").fetchone()[0] == "сохранить задачу"
    assert Store(path).task("old")["status"] == "queued"


def test_parallel_migrations_preserve_old_task(tmp_path):
    import sqlite3
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from agentos.core.state import SCHEMA_VERSION

    path = tmp_path / "old.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE tasks(id TEXT PRIMARY KEY, request TEXT NOT NULL, "
                   "criteria TEXT NOT NULL, status TEXT NOT NULL, created TEXT NOT NULL)")
        db.execute("INSERT INTO tasks VALUES('old', 'сохранить задачу', '', 'queued', 'now')")
    ready = Barrier(6)

    def open_store(_index):
        ready.wait(timeout=5)
        return Store(path).task("old")["request"]

    with ThreadPoolExecutor(max_workers=6) as pool:
        assert list(pool.map(open_store, range(6))) == ["сохранить задачу"] * 6
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_running_owner_cannot_be_stolen(tmp_path, monkeypatch):
    import os

    store = Store(tmp_path / "state.sqlite")
    task = store.create("другая задача")
    store.transition(task, "running")
    other_pid = os.getpid() + 100
    with store.connection() as db:
        db.execute("UPDATE tasks SET owner_pid=?,owner_start=? WHERE id=?", (other_pid, "active", task))
    monkeypatch.setattr("agentos.core.state._owner_alive", lambda pid, start: pid == other_pid and start == "active")
    with pytest.raises(RuntimeError, match="другому работающему"):
        store.transition(task, "running")
    assert store.task(task)["owner_pid"] == other_pid


def test_migration_preserves_project_binding(tmp_path):
    path = tmp_path / "state.sqlite"
    old = Store(path)
    with old.connection() as db:
        db.execute("INSERT INTO projects(id,name,windows_path,wsl_path,mode_sync,privacy,created) "
                   "VALUES(?,?,?,?,?,?,?)",
                   ("p1", "проект", "C:/project", "/tmp/project", "mirror", "confidential", old.now()))
    task_id = old.create("проектная задача", project_id="p1")
    with old.connection() as db:
        db.execute("PRAGMA user_version=8")
    migrated = Store(path)
    assert migrated.task(task_id)["project_id"] == "p1"
    with migrated.connection() as db:
        assert db.execute("SELECT name FROM projects WHERE id='p1'").fetchone()[0] == "проект"
