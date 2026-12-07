"""Транзакционное состояние задач и журнал событий вне рабочих проектов."""
import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

STATES = frozenset(["queued", "running", "awaiting_approval", "pause_requested", "cancel_requested", "paused", "interrupted", "completed", "failed", "cancelled", "done", "gave_up", "verify_failed", "unverified", "stuck", "budget_steps", "budget_time", "context_exhausted", "error"])
SCHEMA_VERSION = 20
_CHANGES: dict[str, int] = {}
INDEXES = (
    "CREATE INDEX IF NOT EXISTS actions_task ON actions(task_id,status)",
    "CREATE INDEX IF NOT EXISTS tasks_project_created ON tasks(project_id,created)",
    "CREATE INDEX IF NOT EXISTS tasks_status_created ON tasks(status,created)",
    "CREATE INDEX IF NOT EXISTS tasks_created ON tasks(created)",
    "CREATE INDEX IF NOT EXISTS project_audit_project ON project_audit(project_id,id)",
)
TRANSITIONS = {
    "queued": {"running", "cancelled"},
    "running": STATES - {"queued"},
    "awaiting_approval": {"queued", "running", "cancel_requested", "cancelled", "interrupted", "error"},
    "pause_requested": {"paused", "interrupted", "cancelled"},
    "cancel_requested": {"cancelled", "interrupted"},
    "paused": {"queued", "running", "cancelled"},
    "interrupted": {"queued", "running", "cancelled"},
    "budget_steps": {"running", "cancelled"},
    "budget_time": {"running", "cancelled"},
    "context_exhausted": {"running", "cancelled"},
    "error": {"running", "cancelled"},
}


def _process_start(pid: int) -> str:
    """Время старта Linux-процесса защищает от повторного использования PID."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        return stat.rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return ""


def gpu_group(kind: str, role: str | None) -> str:
    """Ключ модели на GPU: задачи одной группы не требуют перезагрузки видеопамяти."""
    if kind in {"image", "video"}:
        return "comfyui"
    if kind == "scene":
        return "scene"
    return "ollama:" + (role or "coder")


def pick_candidate(candidates, prefer_group: str | None, max_wait_s: float, now: datetime):
    """Выбор из очереди (уже по порядку создания) с группировкой и защитой от голодания."""
    if not candidates:
        return None
    oldest = candidates[0]
    if prefer_group is None:
        return oldest
    created = datetime.fromisoformat(oldest["created"])
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    if (now - created).total_seconds() > max_wait_s:
        return oldest
    for row in candidates:
        if gpu_group(row["kind"], row["job_role"]) == prefer_group:
            return row
    return oldest


def _owner_alive(pid: int | None, start: str | None) -> bool:
    if not pid or not start:
        return False
    return _process_start(pid) == start

class Store:
    def __init__(self, path):
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            # executescript не используется: он мог бы неявно завершить транзакцию.
            db.execute("BEGIN IMMEDIATE")
            if db.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION:
                raise ValueError("База создана более новой версией Agent-OS. Обновите backend.")
            for statement in (
                """CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, request TEXT NOT NULL,
              criteria TEXT NOT NULL, status TEXT NOT NULL, created TEXT NOT NULL,
              owner_pid INTEGER, owner_start TEXT)""",
                """CREATE TABLE IF NOT EXISTS events(sequence INTEGER PRIMARY KEY AUTOINCREMENT,
              task_id TEXT NOT NULL REFERENCES tasks(id), timestamp TEXT NOT NULL,
              component TEXT NOT NULL, payload TEXT NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS actions(id TEXT PRIMARY KEY,
              task_id TEXT NOT NULL REFERENCES tasks(id), payload TEXT NOT NULL,
              status TEXT NOT NULL, result TEXT)""",
                """CREATE TABLE IF NOT EXISTS checkpoints(task_id TEXT PRIMARY KEY REFERENCES tasks(id),
              step INTEGER NOT NULL, messages TEXT NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS steps(task_id TEXT NOT NULL REFERENCES tasks(id),
              step_id TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL,
              PRIMARY KEY(task_id, step_id))""",
                """CREATE TABLE IF NOT EXISTS summaries(task_id TEXT PRIMARY KEY REFERENCES tasks(id),
              text TEXT NOT NULL, created TEXT NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS recipes(name TEXT PRIMARY KEY, text TEXT NOT NULL,
              updated TEXT NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS generated_usage(name TEXT PRIMARY KEY,
              successes INTEGER NOT NULL DEFAULT 0)""",
                # T19.1: измерения `agentos profile`. Метрики задач (T19.8) считаются из events/actions.
                """CREATE TABLE IF NOT EXISTS metrics(id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL,
              measured_at TEXT NOT NULL, grp TEXT NOT NULL, name TEXT NOT NULL, value REAL, unit TEXT NOT NULL,
              source TEXT NOT NULL, details TEXT NOT NULL DEFAULT '{}')""",
                """CREATE TABLE IF NOT EXISTS projects(
              id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE,
              windows_path TEXT NOT NULL, wsl_path TEXT NOT NULL,
              mode_sync TEXT NOT NULL, privacy TEXT NOT NULL,
              created TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0)""",
                """CREATE TABLE IF NOT EXISTS project_metadata(
              project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
              description TEXT NOT NULL DEFAULT '', stack TEXT NOT NULL DEFAULT 'python', preset TEXT NOT NULL DEFAULT '')""",
                """CREATE TABLE IF NOT EXISTS project_ui_state(
              project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
              section TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY(project_id,section))""",
                "CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL)",
                """CREATE TABLE IF NOT EXISTS allowed_roots(
              path TEXT PRIMARY KEY, added TEXT NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS project_audit(
              id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL,
              timestamp TEXT NOT NULL, action TEXT NOT NULL, details TEXT NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS panel_jobs(
              task_id TEXT PRIMARY KEY REFERENCES tasks(id),
              role TEXT NOT NULL, verify TEXT NOT NULL, options TEXT NOT NULL DEFAULT '{}')""",
                """CREATE TABLE IF NOT EXISTS video_series(
              id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
              created TEXT NOT NULL, fingerprint TEXT NOT NULL,
              start_at TEXT, cutoff_at TEXT, zone TEXT, cancelled_at TEXT,
              revision INTEGER NOT NULL DEFAULT 1)""",
                """CREATE TABLE IF NOT EXISTS video_attempts(
              task_id TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
              series_id TEXT NOT NULL REFERENCES video_series(id) ON DELETE CASCADE,
              item INTEGER NOT NULL, attempt INTEGER NOT NULL, reason TEXT, not_before TEXT,
              review TEXT NOT NULL DEFAULT 'pending', reviewed_at TEXT,
              UNIQUE(series_id,item,attempt))""",
                """CREATE TABLE IF NOT EXISTS video_closed_windows(
              series_id TEXT NOT NULL REFERENCES video_series(id) ON DELETE CASCADE,
              revision INTEGER NOT NULL, start_at TEXT NOT NULL, cutoff_at TEXT NOT NULL,
              zone TEXT NOT NULL, deferred INTEGER NOT NULL, resumed_at TEXT NOT NULL,
              PRIMARY KEY(series_id,revision))""",
                """CREATE TABLE IF NOT EXISTS image_trash(
              task_id TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE, deleted_at TEXT NOT NULL)""",
                "CREATE INDEX IF NOT EXISTS image_trash_expiry ON image_trash(deleted_at)",
                """CREATE TABLE IF NOT EXISTS scene_models(
              id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
              title TEXT, folder TEXT, UNIQUE(project_id,folder))""",
                """CREATE TABLE IF NOT EXISTS scene_versions(
              task_id TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
              model_id TEXT NOT NULL REFERENCES scene_models(id), version INTEGER NOT NULL,
              fingerprint TEXT NOT NULL, parent_task TEXT, UNIQUE(model_id,version))""",
                """CREATE TABLE IF NOT EXISTS scene_ratings(
              task_id TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
              rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5), updated TEXT NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS scene_rating_details(
              task_id TEXT PRIMARY KEY REFERENCES scene_ratings(task_id) ON DELETE CASCADE,
              criteria TEXT NOT NULL, critic_delta INTEGER)""",
                """CREATE TABLE IF NOT EXISTS managed_media(
              task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE, artifact TEXT NOT NULL,
              windows_path TEXT NOT NULL, folder TEXT NOT NULL, filename TEXT NOT NULL,
              digest TEXT NOT NULL, ready INTEGER NOT NULL, PRIMARY KEY(task_id,artifact))""",
                "CREATE UNIQUE INDEX IF NOT EXISTS projects_windows_path_unique ON projects(windows_path)",
                """CREATE TABLE IF NOT EXISTS research(
              id TEXT PRIMARY KEY, project_id TEXT, request TEXT NOT NULL, depth TEXT NOT NULL,
              params TEXT NOT NULL, status TEXT NOT NULL, role TEXT NOT NULL,
              permissions TEXT NOT NULL, stats TEXT NOT NULL DEFAULT '{}',
              created TEXT NOT NULL, started TEXT, finished TEXT)""",
                """CREATE TABLE IF NOT EXISTS research_steps(
              research_id TEXT NOT NULL REFERENCES research(id) ON DELETE CASCADE,
              seq INTEGER NOT NULL, name TEXT NOT NULL, status TEXT NOT NULL,
              detail TEXT, started TEXT, finished TEXT, PRIMARY KEY(research_id,seq))""",
                """CREATE TABLE IF NOT EXISTS research_sources(
              id INTEGER PRIMARY KEY AUTOINCREMENT, research_id TEXT NOT NULL REFERENCES research(id) ON DELETE CASCADE,
              url TEXT NOT NULL, domain TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL,
              http_status INTEGER, content_hash TEXT, excerpt TEXT, relevance INTEGER,
              fail_reason TEXT, fetched_at TEXT)""",
                """CREATE TABLE IF NOT EXISTS research_rows(
              research_id TEXT NOT NULL REFERENCES research(id) ON DELETE CASCADE,
              row_index INTEGER NOT NULL, fields TEXT NOT NULL, source_ids TEXT NOT NULL,
              PRIMARY KEY(research_id,row_index))""",
                """CREATE TABLE IF NOT EXISTS research_report(
              research_id TEXT PRIMARY KEY REFERENCES research(id) ON DELETE CASCADE,
              version INTEGER NOT NULL, markdown TEXT NOT NULL, claims TEXT NOT NULL,
              updated_at TEXT NOT NULL)""",
            ):
                db.execute(statement)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(tasks)")}
            if "owner_pid" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN owner_pid INTEGER")
            if "owner_start" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN owner_start TEXT")
            if "project_id" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN project_id TEXT")
            if "kind" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN kind TEXT NOT NULL DEFAULT 'code'")
            trash_columns = {row["name"] for row in db.execute("PRAGMA table_info(image_trash)")}
            for name in ("phase", "trash_name", "restore_name"):
                if name not in trash_columns:
                    db.execute(f"ALTER TABLE image_trash ADD COLUMN {name} TEXT")
            panel_columns = {row["name"] for row in db.execute("PRAGMA table_info(panel_jobs)")}
            if "options" not in panel_columns:
                db.execute("ALTER TABLE panel_jobs ADD COLUMN options TEXT NOT NULL DEFAULT '{}'")
            db.execute("CREATE INDEX IF NOT EXISTS events_task_sequence ON events(task_id,sequence)")
            # T19.6 (схема 13): карточка и журнал задачи искали действия полным просмотром таблицы.
            for statement in INDEXES:
                db.execute(statement)
            from .conversations import migrate
            migrate(db)
            db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA journal_mode=WAL")
        try:
            with db:
                yield db
            if db.total_changes:
                # T19.6: после фиксации записи — сигнал SSE этого процесса, что пора читать базу.
                _CHANGES[str(self.path)] = _CHANGES.get(str(self.path), 0) + 1
        finally:
            db.close()

    def change_tick(self) -> int:
        """Счётчик записей в базу этим процессом; другие процессы его не меняют."""
        return _CHANGES.get(str(self.path), 0)

    @staticmethod
    def now():
        return datetime.now(UTC).isoformat()

    def create(self, request, criteria="", project_id=None):
        with self.connection() as db:
            return self.insert_task(db, request, criteria, project_id)

    def insert_task(self, db, request, criteria, project_id, kind="code"):
        task_id = uuid.uuid4().hex
        db.execute("INSERT INTO tasks(id,request,criteria,status,created,project_id,kind) VALUES(?,?,?,?,?,?,?)",
                   (task_id, request, criteria, "queued", self.now(), project_id, kind))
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
                """SELECT * FROM tasks WHERE status='queued' AND kind='code'
                   AND id NOT IN (SELECT task_id FROM panel_jobs) ORDER BY created, id""")]

    def claim_next(self, panel_only: bool = False, *, prefer_group: str | None = None,
                   max_wait_s: float = 600, now: datetime | None = None) -> dict | None:
        """Взять следующую задачу; в панели при равных условиях — той же модели (T19.2).

        Задача той же группы (роль Ollama, ComfyUI или 3D), что и предыдущая, берётся
        раньше, чтобы не перезагружать модель. Защита от голодания: если самая старая
        задача ждёт дольше max_wait_s, берётся она.
        """
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            now = now or datetime.now(UTC)
            if panel_only:
                candidates = db.execute("""SELECT tasks.*, panel_jobs.role AS job_role FROM tasks
                    JOIN panel_jobs ON panel_jobs.task_id=tasks.id
                    LEFT JOIN video_attempts AS va ON va.task_id=tasks.id
                    LEFT JOIN video_series AS vs ON vs.id=va.series_id
                    WHERE tasks.status='queued'
                    AND (vs.id IS NULL OR (vs.cancelled_at IS NULL
                         AND (vs.start_at IS NULL OR vs.start_at<=:now)
                         AND (vs.cutoff_at IS NULL OR vs.cutoff_at>:now)
                         AND (va.not_before IS NULL OR va.not_before<=:now)))
                    AND NOT EXISTS
                    (SELECT 1 FROM tasks AS active WHERE active.project_id=tasks.project_id
                     AND active.id!=tasks.id AND (active.status IN
                       ('running','awaiting_approval','pause_requested','cancel_requested') OR
                       (active.status='queued' AND active.id IN
                        (SELECT task_id FROM approvals WHERE status IN ('approved','rejected','expired')))))
                    ORDER BY tasks.created,tasks.id LIMIT 50""",
                    {"now": now.astimezone(UTC).isoformat()}).fetchall()
                row = pick_candidate(candidates, prefer_group, max_wait_s, now)
            else:
                row = db.execute("""SELECT * FROM tasks AS candidate WHERE status='queued' AND kind='code'
                    AND id NOT IN (SELECT task_id FROM panel_jobs) AND NOT EXISTS
                    (SELECT 1 FROM tasks AS active WHERE active.project_id=candidate.project_id
                     AND active.id!=candidate.id AND (active.status IN
                       ('running','awaiting_approval','pause_requested','cancel_requested') OR
                       (active.status='queued' AND active.id IN
                        (SELECT task_id FROM approvals WHERE status IN ('approved','rejected','expired')))))
                    ORDER BY candidate.created,candidate.id LIMIT 1""").fetchone()
            if row is None:
                return None
            pid = os.getpid()
            db.execute("UPDATE tasks SET status='running',owner_pid=?,owner_start=? WHERE id=?",
                       (pid, _process_start(pid), row["id"]))
            self._event(db, row["id"], "state", {"status": "running"})
            return dict(row)

    def finish_recovered_video(self, task_id):
        """Закрыть прерванную задачу после повторной проверки опубликованных файлов."""
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            updated = db.execute("""UPDATE tasks SET status='done' WHERE id=? AND kind='video'
                AND status='interrupted' AND EXISTS (SELECT 1 FROM events
                WHERE task_id=tasks.id AND component='video_result')""", (task_id,))
            if updated.rowcount:
                self._event(db, task_id, "state", {"status": "done", "recovered": True})
            return bool(updated.rowcount)

    def _event(self, db, task_id, component, payload):
        db.execute("INSERT INTO events(task_id,timestamp,component,payload) VALUES(?,?,?,?)",
                   (task_id, self.now(), component, json.dumps(payload, ensure_ascii=False)))

    def transition(self, task_id, status, *, expected=None):
        if status not in STATES:
            raise ValueError("Неизвестное состояние")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status,owner_pid,owner_start FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row is None:
                raise KeyError(task_id)
            current = row["status"]
            if expected is not None and current not in expected:
                return False
            if status != current and status not in TRANSITIONS.get(current, set()):
                raise ValueError(f"Недопустимый переход: {current} → {status}")
            if status == "running":
                if (current in {"running", "awaiting_approval", "cancel_requested"}
                        and row["owner_pid"] != os.getpid()
                        and _owner_alive(row["owner_pid"], row["owner_start"])):
                    raise RuntimeError("Задача уже принадлежит другому работающему процессу")
                project = db.execute("SELECT project_id FROM tasks WHERE id=?", (task_id,)).fetchone()[0]
                if project and db.execute("""SELECT 1 FROM tasks WHERE project_id=? AND id!=?
                    AND status IN ('running','awaiting_approval','pause_requested','cancel_requested')""",
                    (project, task_id)).fetchone():
                    raise RuntimeError("В этом проекте уже выполняется другая задача записи")
            pid = os.getpid() if status in {"running", "awaiting_approval", "pause_requested", "cancel_requested"} else None
            db.execute("UPDATE tasks SET status=?,owner_pid=?,owner_start=? WHERE id=?",
                       (status, pid, _process_start(pid) if pid else None, task_id))
            self._event(db, task_id, "state", {"status": status})
            return True

    def begin_action(self, task_id, payload):
        action_id = uuid.uuid4().hex
        with self.connection() as db:
            db.execute("INSERT INTO actions VALUES(?,?,?,?,NULL)",
                       (action_id, task_id, json.dumps(payload, sort_keys=True), "running"))
            self._event(db, task_id, "action", {"action_id": action_id, "status": "running"})
        return action_id

    def fail_active(self, task_id, error_type, *, status="error"):
        """Завершить активную задачу, сохранив неизвестный исход операции."""
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row is None or row["status"] not in {"running", "awaiting_approval"}:
                return
            actions = db.execute("SELECT id,payload FROM actions WHERE task_id=? AND status='running'",
                                 (task_id,)).fetchall()
            for action in actions:
                stage = json.loads(action["payload"]).get("stage")
                known = stage in {"plan", "model"} or error_type == "ApprovalExpired"
                settled = "finished" if known else "unknown"
                db.execute("UPDATE actions SET status=?,result=? WHERE id=?",
                           (settled, json.dumps({"ok": False, "type": error_type}), action["id"]))
                self._event(db, task_id, "action", {"action_id": action["id"], "status": settled})
            self._event(db, task_id, "error", {"type": error_type})
            db.execute("UPDATE tasks SET status=?,owner_pid=NULL,owner_start=NULL WHERE id=?",
                       (status, task_id))
            self._event(db, task_id, "state", {"status": status})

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
            db.execute("BEGIN IMMEDIATE")
            if panel_only:
                rows = db.execute("""SELECT id,status,owner_pid,owner_start FROM tasks WHERE status IN ('running','pause_requested','awaiting_approval','cancel_requested')
                    AND id IN (SELECT task_id FROM panel_jobs)""").fetchall()
            else:
                rows = db.execute("SELECT id,status,owner_pid,owner_start FROM tasks WHERE status IN ('running','pause_requested','awaiting_approval','cancel_requested')").fetchall()
            rows = [row for row in rows if not _owner_alive(row["owner_pid"], row["owner_start"])]
            rows = [row for row in rows if not (
                row["status"] == "awaiting_approval" and db.execute(
                    "SELECT 1 FROM approvals WHERE task_id=? AND status='pending'", (row["id"],)).fetchone()
                and not db.execute("SELECT 1 FROM actions WHERE task_id=? AND status IN ('running','unknown')",
                                   (row["id"],)).fetchone())]
            for row in rows:
                db.execute("UPDATE actions SET status='unknown' WHERE task_id=? AND status='running'",
                           (row["id"],))
            for row in rows:
                unknown = db.execute("SELECT 1 FROM actions WHERE task_id=? AND status='unknown' LIMIT 1",
                                     (row["id"],)).fetchone() is not None
                if unknown:
                    db.execute("UPDATE approvals SET status='reconciliation' WHERE task_id=? AND status='pending'",
                               (row["id"],))
                status = "cancelled" if row["status"] == "cancel_requested" and not unknown else "interrupted"
                db.execute("UPDATE tasks SET status=?,owner_pid=NULL,owner_start=NULL WHERE id=?",
                           (status, row["id"]))
                self._event(db, row["id"], "recovery", {"status": status, "requires_reconciliation": unknown})
        return len(rows)

    def interrupt(self, task_id, *, expected):
        """Отметить неизвестный исход незавершённых действий при остановке."""
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row is None or row["status"] not in expected:
                return
            db.execute("UPDATE actions SET status='unknown' WHERE task_id=? AND status='running'",
                       (task_id,))
            if row["status"] != "interrupted":
                db.execute("UPDATE tasks SET status='interrupted',owner_pid=NULL,owner_start=NULL WHERE id=?",
                           (task_id,))
                self._event(db, task_id, "state", {"status": "interrupted"})

    def mark_unknown(self, task_id):
        """Сохранить неоднозначный исход перед окончательной отменой."""
        with self.connection() as db:
            db.execute("UPDATE actions SET status='unknown' WHERE task_id=? AND status='running'",
                       (task_id,))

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
