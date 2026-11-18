"""Команды локального бота. Любой ответ остаётся черновиком Outbox до подтверждения."""

import os

import httpx

from .comfyui import validate_art_request
from .communications import CommStore
from .conversations import History
from .outbox import Outbox
from .panel_media import local_ollama
from .privacy import scan


class TelegramBot:
    def __init__(self, worker):
        self.worker, self.cfg = worker, worker.router.cfg.telegram
        self.store = worker.store
        self.comm = CommStore(worker.data_dir / "communications.sqlite")
        self.outbox = Outbox(self.comm)

    def dispatch(self, update):
        if not self.cfg.enabled:
            raise PermissionError("Telegram выключен")
        message = update.get("message", {})
        user, external = message.get("from", {}).get("id"), message.get("chat", {}).get("id")
        if user not in self.cfg.allowed_users or external not in self.cfg.allowed_chats:
            raise PermissionError("Доступ к боту не разрешён")
        text, identifier = message.get("text", ""), update.get("update_id")
        if not isinstance(identifier, int) or not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise ValueError("Нужны update_id и текст до 4000 символов. Upload через бота не поддерживается")
        if scan(text):
            raise ValueError("Не передавайте боту секреты и чувствительные данные")
        if not local_ollama(self.worker.router) or self.cfg.role not in self.worker.router.cfg.roles:
            raise ValueError("Нужна настроенная локальная роль Ollama")
        with self.store.connection() as db:
            prior = db.execute("SELECT * FROM telegram_updates WHERE update_id=?", (identifier,)).fetchone()
            if prior:
                if not prior["reply_draft"]:
                    raise ValueError("Update имеет незавершённый результат. Проверьте локальную историю")
                return dict(prior)
        command, _, body = text.partition(" ")
        kind = "image" if command == "/imagine" else "code"
        chat, contact = self.binding(user, external, kind)
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM telegram_updates WHERE update_id=?", (identifier,)).fetchone():
                raise ValueError("Update уже обрабатывается; повтор не выполняется")
            db.execute("INSERT INTO telegram_updates VALUES(?,NULL,?,NULL,NULL)", (identifier, contact))
        task = None
        if command == "/imagine":
            # Флажок в команде больше не заменяет подтверждение проекта (S17); старая форма принимается.
            body = body.removeprefix("--adult-fictional ").strip()
            from .art_consent import ArtConsent

            validate_art_request(body, ArtConsent(self.store).confirmed(self.cfg.project_id))
            project = self.worker.projects.show(self.cfg.project_id) if self.cfg.project_id else None
            options = {"provider": "comfyui", "confirmed": False, "prompt": body,
                       "adult_fictional": True, "chat_id": chat,
                       "options": {"checkpoint": self.cfg.checkpoint, "workflow": self.cfg.image_workflow}}
            adapter = self.worker.media.image_provider(options, project, None)
            if adapter.external:
                raise PermissionError("Бот использует только локальный ComfyUI")
            options["options"] = adapter.validate(options["options"])
            task = self.worker.enqueue(body, "", self.cfg.project_id, "image", options)
            reply = "Генерация поставлена в локальную очередь. ID: " + task
        elif command in {"/cancel", "/status"}:
            task_row = self.store.task(body.strip())
            with self.store.connection() as db:
                owns = db.execute("SELECT 1 FROM telegram_bindings WHERE user_id=? AND external_chat=? AND chat_id=?",
                                  (str(user), str(external), task_row["chat_id"])).fetchone()
            if not owns:
                raise PermissionError("Задача другого диалога")
            if command == "/cancel":
                self.worker.cancel(task_row["id"])
            reply = "Статус: " + self.store.task(task_row["id"])["status"]
        elif command in {"/start", "/help"}:
            reply = "Локальный чат Ollama; /imagine --adult-fictional описание; /status ID; /cancel ID. Ответы требуют подтверждения Outbox."
        else:
            task = self.worker.enqueue(text, "", self.cfg.project_id, "chat", {"chat_id": chat, "role": self.cfg.role})
            reply = "Сообщение принято локальной моделью. ID: " + task
        draft = self.comm.draft(contact, reply)
        with self.store.connection() as db:
            db.execute("UPDATE telegram_updates SET task_id=?,reply_draft=? WHERE update_id=?", (task, draft, identifier))
        return {"task_id": task, "reply_draft": draft}

    def binding(self, user, external, kind):
        key = self.cfg.project_id or ""
        with self.store.connection() as db:
            row = db.execute("SELECT chat_id,contact_id FROM telegram_bindings "
                             "WHERE user_id=? AND external_chat=? AND project_key=? AND kind=?",
                             (str(user), str(external), key, kind)).fetchone()
            if row:
                return row["chat_id"], row["contact_id"]
        # Контакт создаётся только для явно заданного allowlist, имена из update не копируются.
        with self.comm.connection() as db:
            contact = db.execute("SELECT id FROM contacts WHERE channel='telegram' AND address=?", (str(external),)).fetchone()
        contact_id = contact[0] if contact else self.comm.add_contact(
            "Разрешённый Telegram", "telegram", str(external), self.store.now(), "explicit-allowlist")
        chat = History(self.store).create("Telegram", self.cfg.project_id, kind)
        with self.store.connection() as db:
            db.execute("INSERT INTO telegram_bindings VALUES(?,?,?,?,?,?)",
                       (str(user), str(external), key, kind, chat["id"], contact_id))
        return chat["id"], contact_id

    def collect_ready(self):
        with self.store.connection() as db:
            rows = db.execute("SELECT * FROM telegram_updates WHERE task_id IS NOT NULL AND result_draft IS NULL").fetchall()
        count = 0
        for row in rows:
            task = self.store.task(row["task_id"])
            if task["status"] in {"queued", "running", "awaiting_approval", "cancel_requested"}:
                continue
            with self.store.connection() as db:
                if not db.execute("UPDATE telegram_updates SET result_draft='reserved' WHERE update_id=? "
                                  "AND result_draft IS NULL", (row["update_id"],)).rowcount:
                    continue
            project = self.worker.projects.show(task["project_id"]) if task["project_id"] else None
            private = project and project["privacy"] != "open"
            if task["kind"] == "image" and task["status"] == "done" and not private:
                with self.worker.media.workspace(task["id"]).open_file("image.png", "rb") as stream:
                    data = stream.read(5_000_001)
                draft = self.outbox.draft_image(row["contact_id"], "Готово: " + task["id"], data)
            else:
                text = "Статус: " + task["status"] + ". Результат доступен в локальной панели."
                if task["kind"] == "chat" and task["status"] == "done" and not private:
                    with self.store.connection() as db:
                        message = db.execute("SELECT content FROM messages WHERE task_id=? AND role='assistant'",
                                              (task["id"],)).fetchone()
                    candidate = message["content"] if message else ""
                    if candidate and not scan(candidate):
                        text = candidate[:4000]
                draft = self.comm.draft(row["contact_id"], text)
            with self.store.connection() as db:
                db.execute("UPDATE telegram_updates SET result_draft=? WHERE update_id=?", (draft, row["update_id"]))
            count += 1
        return count

    def poll_once(self, client=None):
        if not self.cfg.enabled:
            raise PermissionError("Telegram выключен")
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        if not token:
            raise ValueError("Не настроен TELEGRAM_BOT_TOKEN")
        with self.store.connection() as db:
            row = db.execute("SELECT value FROM settings WHERE key='telegram_offset'").fetchone()
        owns = client is None
        client = client or httpx.Client(trust_env=False, follow_redirects=False)
        try:
            response = client.post(f"https://api.telegram.org/bot{token}/getUpdates",
                                   json={"offset": int(row[0]) if row else 0, "timeout": 0,
                                         "limit": 10, "allowed_updates": ["message"]}, timeout=10)
            response.raise_for_status()
            data = response.json()
            if not data.get("ok") or not isinstance(data.get("result"), list):
                raise ValueError("Неверный ответ Telegram")
            count = 0
            for update in data["result"][:10]:
                try:
                    self.dispatch(update)
                    count += 1
                except (PermissionError, ValueError, KeyError):
                    pass
                with self.store.connection() as db:
                    db.execute("INSERT OR REPLACE INTO settings VALUES('telegram_offset',?)",
                               (str(int(update["update_id"]) + 1),))
            self.collect_ready()
            return count
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            raise RuntimeError("Не удалось прочитать Telegram updates; секретные детали скрыты") from None
        finally:
            if owns:
                client.close()
