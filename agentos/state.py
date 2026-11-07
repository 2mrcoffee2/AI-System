"""Транзакционное состояние задач и журнал событий вне рабочих проектов."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import json
import os
import sqlite3
import uuid

STATES = frozenset("queued running awaiting_approval pause_requested paused interrupted completed failed cancelled done gave_up verify_failed stuck budget_steps budget_time context_exhausted error".split())
TRANSITIONS = {
    "queued": {"running", "paused", "cancelled"},
    "running": STATES - {"queued"},
    "awaiting_approval": {"running", "cancelled", "interrupted"},
    "pause_requested": {"paused", "interrupted", "cancelled"},
    "paused": {"queued", "running", "cancelled"},
    "interrupted": {"queued", "running", "paused", "cancelled"},
    "budget_steps": {"running", "paused", "cancelled"},
    "budget_time": {"running", "paused", "cancelled"},
    "context_exhausted": {"running", "paused", "cancelled"},
    "error": {"running", "paused", "cancelled"},
}


def _process_start(pid: int) -> str:
    """Время старта Linux-процесса защищает от повторного использования PID."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        return stat.rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return ""


def _owner_alive(pid: int | None, start: str | None) -> bool:
    if not pid or not start:
        return False
    return _process_start(pid) == start

class Store:
    def __init__(self, path):
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, request TEXT NOT NULL,
              criteria TEXT NOT NULL, status TEXT NOT NULL, created TEXT NOT NULL,
              owner_pid INTEGER, owner_start TEXT);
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
            CREATE TABLE IF NOT EXISTS projects(
              id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE,
              windows_path TEXT NOT NULL, wsl_path TEXT NOT NULL,
              mode_sync TEXT NOT NULL, privacy TEXT NOT NULL,
              created TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS allowed_roots(
              path TEXT PRIMARY KEY, added TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS project_audit(
              id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL,
              timestamp TEXT NOT NULL, action TEXT NOT NULL, details TEXT NOT NULL);
            CREATE UNIQUE INDEX IF NOT EXISTS projects_windows_path_unique ON projects(windows_path);
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(tasks)")}
            if "owner_pid" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN owner_pid INTEGER")
            if "owner_start" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN owner_start TEXT")
            if "project_id" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN project_id TEXT")
            db.execute("PRAGMA user_version=9")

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

    def create(self, request, criteria="", project_id=None):
        task_id = uuid.uuid4().hex
        with self.connection() as db:
            db.execute("INSERT INTO tasks(id,request,criteria,status,created,project_id) VALUES(?,?,?,?,?,?)",
                       (task_id, request, criteria, "queued", self.now(), project_id))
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
                    WHERE tasks.status='queued' AND NOT EXISTS
                    (SELECT 1 FROM tasks AS active WHERE active.project_id=tasks.project_id
                     AND active.id!=tasks.id AND active.status IN ('running','awaiting_approval','pause_requested'))
                    ORDER BY tasks.created,tasks.id LIMIT 1""").fetchone()
            else:
                row = db.execute("""SELECT * FROM tasks AS candidate WHERE status='queued' AND NOT EXISTS
                    (SELECT 1 FROM tasks AS active WHERE active.project_id=candidate.project_id
                     AND active.id!=candidate.id AND active.status IN ('running','awaiting_approval','pause_requested'))
                    ORDER BY candidate.created,candidate.id LIMIT 1""").fetchone()
            if row is None:
                return None
            pid = os.getpid()
            db.execute("UPDATE tasks SET status='running',owner_pid=?,owner_start=? WHERE id=?",
                       (pid, _process_start(pid), row["id"]))
            self._event(db, row["id"], "state", {"status": "running"})
            return dict(row)

    def _event(self, db, task_id, component, payload):
        db.execute("INSERT INTO events(task_id,timestamp,component,payload) VALUES(?,?,?,?)",
                   (task_id, self.now(), component, json.dumps(payload, ensure_ascii=False)))

    def transition(self, task_id, status):
        if status not in STATES:
            raise ValueError("Неизвестное состояние")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row is None:
                raise KeyError(task_id)
            current = row["status"]
            if status != current and status not in TRANSITIONS.get(current, set()):
                raise ValueError(f"Недопустимый переход: {current} → {status}")
            if status == "running":
                project = db.execute("SELECT project_id FROM tasks WHERE id=?", (task_id,)).fetchone()[0]
                if project and db.execute("""SELECT 1 FROM tasks WHERE project_id=? AND id!=?
                    AND status IN ('running','awaiting_approval','pause_requested')""",
                    (project, task_id)).fetchone():
                    raise RuntimeError("В этом проекте уже выполняется другая задача записи")
            pid = os.getpid() if status in {"running", "awaiting_approval", "pause_requested"} else None
            db.execute("UPDATE tasks SET status=?,owner_pid=?,owner_start=? WHERE id=?",
                       (status, pid, _process_start(pid) if pid else None, task_id))
            self._event(db, task_id, "state", {"status": status})
            if status in {"failed", "gave_up", "verify_failed", "stuck", "budget_steps",
                          "budget_time", "context_exhausted", "error"}:
                from .failures import classify_failure
                history = [dict(item) for item in db.execute(
                    "SELECT component,payload FROM events WHERE task_id=? ORDER BY sequence", (task_id,))]
                self._event(db, task_id, "failure", {"category": classify_failure(status, history)})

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
                rows = db.execute("""SELECT id,owner_pid,owner_start FROM tasks WHERE status IN ('running','pause_requested','awaiting_approval')
                    AND id IN (SELECT task_id FROM panel_jobs)""").fetchall()
            else:
                rows = db.execute("SELECT id,owner_pid,owner_start FROM tasks WHERE status IN ('running','pause_requested','awaiting_approval')").fetchall()
            rows = [row for row in rows if not _owner_alive(row["owner_pid"], row["owner_start"])]
            for row in rows:
                db.execute("UPDATE actions SET status='unknown' WHERE task_id=? AND status='running'",
                           (row["id"],))
            for row in rows:
                db.execute("UPDATE tasks SET status='interrupted',owner_pid=NULL,owner_start=NULL WHERE id=?",
                           (row["id"],))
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
