"""Транзакционное состояние задач и журнал событий вне рабочих проектов."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import json
import sqlite3
import uuid

STATES = frozenset("queued running awaiting_approval pause_requested paused interrupted completed failed cancelled done gave_up verify_failed stuck budget_steps budget_time context_exhausted error".split())

class Store:
    def __init__(self, path):
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, request TEXT NOT NULL,
              criteria TEXT NOT NULL, status TEXT NOT NULL, created TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events(sequence INTEGER PRIMARY KEY AUTOINCREMENT,
              task_id TEXT NOT NULL REFERENCES tasks(id), timestamp TEXT NOT NULL,
              component TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS actions(id TEXT PRIMARY KEY,
              task_id TEXT NOT NULL REFERENCES tasks(id), payload TEXT NOT NULL,
              status TEXT NOT NULL, result TEXT);
            CREATE TABLE IF NOT EXISTS checkpoints(task_id TEXT PRIMARY KEY REFERENCES tasks(id),
              step INTEGER NOT NULL, messages TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS steps(task_id TEXT NOT NULL REFERENCES tasks(id),
              step_id TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL,
              PRIMARY KEY(task_id, step_id));
            CREATE TABLE IF NOT EXISTS summaries(task_id TEXT PRIMARY KEY REFERENCES tasks(id),
              text TEXT NOT NULL, created TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS recipes(name TEXT PRIMARY KEY, text TEXT NOT NULL,
              updated TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS generated_usage(name TEXT PRIMARY KEY,
              successes INTEGER NOT NULL DEFAULT 0);
            PRAGMA user_version=4;
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA journal_mode=WAL")
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def now():
        return datetime.now(timezone.utc).isoformat()

    def create(self, request, criteria=""):
        task_id = uuid.uuid4().hex
        with self.connection() as db:
            db.execute("INSERT INTO tasks VALUES(?,?,?,?,?)",
                       (task_id, request, criteria, "queued", self.now()))
            self._event(db, task_id, "state", {"status": "queued"})
        return task_id

    def task(self, task_id: str) -> dict:
        with self.connection() as db:
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if row is None:
            raise KeyError(task_id)
        return dict(row)

    def queued(self) -> list[dict]:
        with self.connection() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM tasks WHERE status='queued' ORDER BY created, id")]

    def claim_next(self, panel_only: bool = False) -> dict | None:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if panel_only:
                row = db.execute("""SELECT tasks.* FROM tasks JOIN panel_jobs ON panel_jobs.task_id=tasks.id
                    WHERE tasks.status='queued' ORDER BY tasks.created,tasks.id LIMIT 1""").fetchone()
            else:
                row = db.execute("SELECT * FROM tasks WHERE status='queued' ORDER BY created, id LIMIT 1").fetchone()
            if row is None:
                return None
            db.execute("UPDATE tasks SET status='running' WHERE id=?", (row["id"],))
            self._event(db, row["id"], "state", {"status": "running"})
            return dict(row)

    def _event(self, db, task_id, component, payload):
        db.execute("INSERT INTO events(task_id,timestamp,component,payload) VALUES(?,?,?,?)",
                   (task_id, self.now(), component, json.dumps(payload, ensure_ascii=False)))

    def transition(self, task_id, status):
        if status not in STATES:
            raise ValueError("Неизвестное состояние")
        with self.connection() as db:
            if not db.execute("UPDATE tasks SET status=? WHERE id=?", (status, task_id)).rowcount:
                raise KeyError(task_id)
            self._event(db, task_id, "state", {"status": status})

    def begin_action(self, task_id, payload):
        action_id = uuid.uuid4().hex
        with self.connection() as db:
            db.execute("INSERT INTO actions VALUES(?,?,?,?,NULL)",
                       (action_id, task_id, json.dumps(payload, sort_keys=True), "running"))
            self._event(db, task_id, "action", {"action_id": action_id, "status": "running"})
        return action_id

    def finish_action(self, action_id, result):
        with self.connection() as db:
            row = db.execute("SELECT * FROM actions WHERE id=?", (action_id,)).fetchone()
            if row is None or row["status"] != "running":
                raise ValueError("Действие отсутствует или уже завершено")
            db.execute("UPDATE actions SET status=?,result=? WHERE id=?",
                       ("finished", json.dumps(result), action_id))
            self._event(db, row["task_id"], "action", {"action_id": action_id, "status": "finished"})

    def recover(self, panel_only: bool = False):
        with self.connection() as db:
            if panel_only:
                rows = db.execute("""SELECT id FROM tasks WHERE status IN ('running','pause_requested')
                    AND id IN (SELECT task_id FROM panel_jobs)""").fetchall()
            else:
                rows = db.execute("SELECT id FROM tasks WHERE status IN ('running','pause_requested')").fetchall()
            for row in rows:
                db.execute("UPDATE actions SET status='unknown' WHERE task_id=? AND status='running'",
                           (row["id"],))
            for row in rows:
                db.execute("UPDATE tasks SET status='interrupted' WHERE id=?", (row["id"],))
                self._event(db, row["id"], "recovery", {"status": "interrupted", "requires_reconciliation": True})
        return len(rows)

    def events(self, task_id, after=0, limit=500):
        with self.connection() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM events WHERE task_id=? AND sequence>? ORDER BY sequence LIMIT ?",
                (task_id, after, min(max(limit, 1), 1000)))]

    def save_checkpoint(self, task_id: str, step: int, messages: list[dict]) -> None:
        """Записать историю и событие одного хода одной транзакцией."""
        with self.connection() as db:
            db.execute("INSERT INTO checkpoints(task_id,step,messages) VALUES(?,?,?) "
                       "ON CONFLICT(task_id) DO UPDATE SET step=excluded.step,messages=excluded.messages",
                       (task_id, step, json.dumps(messages, ensure_ascii=False)))
            self._event(db, task_id, "checkpoint", {"step": step})

    def load_checkpoint(self, task_id: str) -> tuple[int, list[dict]]:
        with self.connection() as db:
            row = db.execute("SELECT step,messages FROM checkpoints WHERE task_id=?", (task_id,)).fetchone()
        if row is None:
            raise KeyError(task_id)
        return row["step"], json.loads(row["messages"])

    def save_step(self, task_id: str, step_id: str, status: str, payload: dict) -> None:
        with self.connection() as db:
            db.execute("INSERT INTO steps(task_id,step_id,status,payload) VALUES(?,?,?,?) "
                       "ON CONFLICT(task_id,step_id) DO UPDATE SET status=excluded.status,payload=excluded.payload",
                       (task_id, step_id, status, json.dumps(payload, ensure_ascii=False)))
            self._event(db, task_id, "step", {"step_id": step_id, "status": status})

    def save_summary(self, task_id: str, text: str) -> None:
        with self.connection() as db:
            db.execute("INSERT INTO summaries(task_id,text,created) VALUES(?,?,?) "
                       "ON CONFLICT(task_id) DO UPDATE SET text=excluded.text,created=excluded.created",
                       (task_id, text, self.now()))
            self._event(db, task_id, "summary", {"chars": len(text)})

    def save_recipe(self, name: str, text: str) -> None:
        with self.connection() as db:
            db.execute("INSERT INTO recipes(name,text,updated) VALUES(?,?,?) "
                       "ON CONFLICT(name) DO UPDATE SET text=excluded.text,updated=excluded.updated",
                       (name, text, self.now()))

    def recipes(self) -> list[dict]:
        with self.connection() as db:
            return [dict(row) for row in db.execute("SELECT * FROM recipes ORDER BY name")]

    def record_generated_use(self, name: str, success: bool) -> int:
        with self.connection() as db:
            db.execute("INSERT INTO generated_usage(name,successes) VALUES(?,?) "
                       "ON CONFLICT(name) DO UPDATE SET successes=successes+excluded.successes",
                       (name, int(success)))
            return db.execute("SELECT successes FROM generated_usage WHERE name=?", (name,)).fetchone()[0]

    def generated_successes(self, name: str) -> int:
        with self.connection() as db:
            row = db.execute("SELECT successes FROM generated_usage WHERE name=?", (name,)).fetchone()
        return row[0] if row else 0
