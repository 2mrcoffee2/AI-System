"""Диалоги, сообщения и точные продолжения задач в существующей SQLite."""

import hashlib
import json
import uuid


def migrate(db):
    for statement in (
        """CREATE TABLE IF NOT EXISTS chats(
            id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(id), title TEXT NOT NULL,
            kind TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL,
            archived INTEGER NOT NULL DEFAULT 0, memory_enabled INTEGER NOT NULL DEFAULT 0)""",
        """CREATE TABLE IF NOT EXISTS messages(
            sequence INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL REFERENCES chats(id),
            role TEXT NOT NULL, content TEXT NOT NULL, created TEXT NOT NULL,
            task_id TEXT REFERENCES tasks(id), UNIQUE(task_id,role))""",
        """CREATE TABLE IF NOT EXISTS approvals(
            id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id), name TEXT NOT NULL,
            arguments TEXT NOT NULL, digest TEXT NOT NULL, status TEXT NOT NULL, created TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS continuations(
            task_id TEXT PRIMARY KEY REFERENCES tasks(id), step INTEGER NOT NULL,
            messages TEXT NOT NULL, calls TEXT NOT NULL, action_id TEXT REFERENCES actions(id))""",
        """CREATE TABLE IF NOT EXISTS project_preferences(
            project_id TEXT PRIMARY KEY REFERENCES projects(id), memory_enabled INTEGER NOT NULL DEFAULT 0)""",
        """CREATE TABLE IF NOT EXISTS project_memory(
            id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
            content TEXT NOT NULL, digest TEXT NOT NULL, source TEXT NOT NULL,
            created TEXT NOT NULL, updated TEXT NOT NULL, UNIQUE(project_id,digest))""",
        "CREATE INDEX IF NOT EXISTS messages_chat_sequence ON messages(chat_id,sequence)",
        """CREATE TABLE IF NOT EXISTS telegram_bindings(
            user_id TEXT NOT NULL, external_chat TEXT NOT NULL, project_key TEXT NOT NULL,
            kind TEXT NOT NULL, chat_id TEXT NOT NULL REFERENCES chats(id), contact_id TEXT NOT NULL,
            PRIMARY KEY(user_id,external_chat,project_key,kind))""",
        """CREATE TABLE IF NOT EXISTS telegram_owner_audit(
            id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, body_sha256 TEXT NOT NULL,
            timestamp TEXT NOT NULL, result TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS telegram_updates(
            update_id INTEGER PRIMARY KEY, task_id TEXT REFERENCES tasks(id),
            contact_id TEXT NOT NULL, reply_draft TEXT, result_draft TEXT)""",
    ):
        db.execute(statement)
    columns = {row["name"] for row in db.execute("PRAGMA table_info(tasks)")}
    if "chat_id" not in columns:
        db.execute("ALTER TABLE tasks ADD COLUMN chat_id TEXT REFERENCES chats(id)")
    if "archived" not in columns:
        db.execute("ALTER TABLE tasks ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")


def fingerprint(name, arguments):
    return hashlib.sha256(json.dumps([name, arguments], sort_keys=True,
                                     ensure_ascii=False).encode()).hexdigest()


class History:
    def __init__(self, store):
        self.store = store

    def chat(self, identifier, db=None):
        if db is None:
            with self.store.connection() as connection:
                return self.chat(identifier, connection)
        row = db.execute("SELECT * FROM chats WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise KeyError("Диалог не найден")
        return dict(row)

    def create(self, title, project_id=None, kind="code", memory_enabled=False):
        if kind not in {"code", "scene", "image"} or not title.strip() or len(title) > 120:
            raise ValueError("Неверное название или вид диалога")
        with self.store.connection() as db:
            if project_id and not db.execute("SELECT 1 FROM projects WHERE id=? AND archived=0",
                                            (project_id,)).fetchone():
                raise ValueError("Проект недоступен")
            identifier, now = uuid.uuid4().hex, self.store.now()
            db.execute("INSERT INTO chats VALUES(?,?,?,?,?,?,0,?)",
                       (identifier, project_id, title.strip(), kind, now, now, bool(memory_enabled)))
        return self.chat(identifier)

    def attach(self, db, task_id, chat_id, project_id, kind, content):
        chat = self.chat(chat_id, db)
        expected_kind = "code" if kind == "chat" else kind
        if chat["archived"] or chat["project_id"] != project_id or chat["kind"] != expected_kind:
            raise ValueError("Диалог принадлежит другому проекту/разделу или архивирован")
        db.execute("UPDATE tasks SET chat_id=? WHERE id=?", (chat_id, task_id))
        self.message(db, chat_id, "user", content, task_id)

    def message(self, db, chat_id, role, content, task_id=None):
        if role not in {"user", "assistant"}:
            raise ValueError("Неверная роль сообщения")
        db.execute("INSERT OR IGNORE INTO messages(chat_id,role,content,created,task_id) VALUES(?,?,?,?,?)",
                   (chat_id, role, content[:20000], self.store.now(), task_id))
        db.execute("UPDATE chats SET updated=? WHERE id=?", (self.store.now(), chat_id))

    def context(self, chat_id, exclude_task=None, through_task=None):
        with self.store.connection() as db:
            boundary = db.execute("SELECT sequence FROM messages WHERE chat_id=? AND task_id=? AND role='user'",
                                  (chat_id, through_task or exclude_task or "")).fetchone()
            upper = boundary[0] if boundary else 9223372036854775807
            rows = db.execute("SELECT role,content FROM messages WHERE chat_id=? "
                              "AND sequence<=? AND (task_id IS NULL OR task_id!=?) ORDER BY sequence DESC LIMIT 20",
                              (chat_id, upper, exclude_task or "")).fetchall()
        return [{"role": row["role"], "content": row["content"][:2000]} for row in reversed(rows)]

    def complete(self, task_id, content=None):
        task = self.store.task(task_id)
        if not task["chat_id"] or task["status"] in {"queued", "running", "awaiting_approval", "cancel_requested"}:
            return
        if content is None:
            content = "Итог задачи: " + task["status"] + ". Файлы, diff и отчёт доступны в карточке задачи."
            with self.store.connection() as db:
                row = db.execute("SELECT result FROM actions WHERE task_id=? AND status='finished' "
                                 "AND json_extract(payload,'$.stage')='model' ORDER BY rowid DESC LIMIT 1",
                                 (task_id,)).fetchone()
            if row:
                message = json.loads(row["result"]).get("message", {}).get("content", "")
                if message:
                    content = message[:4000] + "\n\n" + content
        with self.store.connection() as db:
            self.message(db, task["chat_id"], "assistant", content, task_id)

    def save_continuation(self, task_id, step, messages, calls, action_id=None):
        with self.store.connection() as db:
            db.execute("INSERT OR REPLACE INTO continuations VALUES(?,?,?,?,?)",
                       (task_id, step, json.dumps(messages), json.dumps(calls), action_id))

    def continuation(self, task_id):
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM continuations WHERE task_id=?", (task_id,)).fetchone()
            if row is None:
                return None
            result = dict(row)
            result["messages"], result["calls"] = json.loads(row["messages"]), json.loads(row["calls"])
            if row["action_id"]:
                action = db.execute("SELECT status,result FROM actions WHERE id=?", (row["action_id"],)).fetchone()
                result["result"] = json.loads(action["result"]) if action and action["result"] else None
        return result
