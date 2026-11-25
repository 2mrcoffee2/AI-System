"""Команды локального бота. Любой ответ остаётся черновиком Outbox до подтверждения."""

import hashlib
import hmac
import json
import logging
import os

import httpx

from .comfyui import ComfyUIProvider, validate_art_request
from .communications import CommStore
from .conversations import History
from .outbox import Outbox
from .panel_media import local_ollama
from .privacy import scan
from .telegram_owner import deliver_owner


def recipient_key(identifier):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if not token:
        raise ValueError("Не настроен TELEGRAM_BOT_TOKEN")
    return "bot:" + hmac.new(token.encode(), str(identifier).encode(), hashlib.sha256).hexdigest()


def resolve_recipient(cfg, address):
    if cfg.enabled:
        for identifier in cfg.allowed_ids:
            if hmac.compare_digest(recipient_key(identifier), address):
                return identifier
    return None


class TelegramBot:
    def __init__(self, worker):
        self.worker, self.cfg = worker, worker.router.cfg.telegram
        self.store = worker.store
        self.comm = CommStore(worker.data_dir / "communications.sqlite")
        self.outbox = Outbox(self.comm)

    def dispatch(self, update, *, client=None):
        if not self.cfg.enabled:
            raise PermissionError("Telegram выключен")
        if self.cfg.owner_id is not None or self.cfg.allowed_ids:
            return self.dispatch_configured(update, client=client)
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
            if isinstance(adapter, ComfyUIProvider):
                body, options["description"], options["options"] = self.worker.media.prepare_comfy(
                    body, "", options["options"], adapter, self.cfg.project_id)
                options["prompt"] = body
            else:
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

    def binding(self, user, external, kind, project_id=None, *, configured=False):
        project_id = project_id if configured else self.cfg.project_id
        key = project_id or ""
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
        chat = History(self.store).create("Telegram", project_id, kind)
        with self.store.connection() as db:
            db.execute("INSERT INTO telegram_bindings VALUES(?,?,?,?,?,?)",
                       (str(user), str(external), key, kind, chat["id"], contact_id))
        return chat["id"], contact_id

    def dispatch_configured(self, update, *, client=None):
        callback_query = update.get("callback_query")
        message = update.get("message") or {}
        if isinstance(callback_query, dict):
            choice, _, data = str(callback_query.get("data", "")).partition(":")
            if choice not in {"a", "r"} or data.count(":") != 1:
                raise ValueError("Кнопка не распознана")
            command = "/approve" if choice == "a" else "/reject"
            message = {"from": callback_query.get("from"), "chat": (callback_query.get("message") or {}).get("chat"),
                       "text": command + " " + data.replace(":", " ")}
        chat = message.get("chat") or {}
        user, external = (message.get("from") or {}).get("id"), chat.get("id")
        if (type(user) is not int or type(external) is not int or user not in self.cfg.allowed_ids
                or not (chat.get("type") == "private" and user == external
                        or chat.get("type") in {"group", "supergroup"} and external < 0
                        and external in self.cfg.allowed_ids)):
            logging.getLogger(__name__).info("Telegram: обновление отклонено списком доступа")
            raise PermissionError("Доступ к боту не разрешён")
        text, identifier = message.get("text"), update.get("update_id")
        if type(identifier) is not int or not isinstance(text, str) or not 0 < len(text.strip()) <= 4000:
            raise ValueError("Нужна текстовая команда до 4000 знаков")
        if scan(text):
            raise ValueError("Не передавайте боту секреты и чувствительные данные")
        command, _, argument = text.strip().partition(" ")
        commands = {"/start", "/help", "/status", "/tasks", "/new", "/cancel", "/approve", "/reject"}
        if command not in commands or (command in {"/new", "/cancel", "/approve", "/reject"}
                                       and (user != self.cfg.owner_id or chat.get("type") != "private")):
            raise PermissionError("Команда доступна только в локальной панели или владельцу в личном чате")
        sender, recipient = recipient_key(user), recipient_key(external)
        project_id, description = None, ""
        if command == "/new":
            project_name, _, description = argument.partition(":")
            project_id = next((p["id"] for p in self.worker.projects.list()
                               if project_name.strip() in {p["id"], p["name"]}), None)
            if not project_id or not description.strip():
                raise ValueError("Используйте /new <проект>: <описание>")
        dialog, contact = self.binding(sender, recipient, "code", project_id, configured=True)
        with self.store.connection() as db:
            claimed = db.execute("INSERT OR IGNORE INTO telegram_updates VALUES(?,NULL,?,NULL,NULL)",
                                 (identifier, contact)).rowcount
            tasks = db.execute("SELECT id,status FROM tasks WHERE archived=0 AND chat_id IN "
                               "(SELECT chat_id FROM telegram_bindings WHERE user_id=? AND external_chat=?) "
                               "ORDER BY created DESC LIMIT 20", (sender, recipient)).fetchall()
        if not claimed:
            raise ValueError("Обновление уже обработано")
        task_id, callback = None, None
        template, items = None, []
        if command == "/new":
            from .panel import NewTask

            task_id = self.worker.add(NewTask(request=description.strip(), project_id=project_id,
                                               chat_id=dialog, autonomy="ask-always"))
            reply = "Задача поставлена в очередь: " + task_id
            template, items = "accepted", [(task_id, "queued")]
        elif command in {"/status", "/tasks"}:
            active = {"queued", "running", "awaiting_approval", "cancel_requested"}
            items = [(t['id'], t['status']) for t in tasks if command == "/tasks" or t['status'] in active]
            template = command[1:]
            reply = "\n".join(f"Задача {identifier} · {status}" for identifier, status in items) or "Задач нет."
        elif command == "/cancel":
            if argument.strip() not in {t["id"] for t in tasks}:
                raise PermissionError("Можно отменять только свои задачи")
            self.worker.cancel(argument.strip())
            reply = "Отмена запрошена."
            template = "cancel"
        elif command in {"/approve", "/reject"}:
            reply, callback = self.decide(command, argument, tasks)
        else:
            reply = "/status, /tasks, /new <проект>: <описание>, /cancel <id>, /approve <id>, /reject <id>. Ответы проверяются в Outbox."
        automatic = (template and user == external == self.cfg.owner_id and chat.get("type") == "private"
                     and deliver_owner(self.cfg, self.store, self.comm, contact, template, items, client=client))
        draft = "auto" if automatic else self.comm.draft(contact, reply, callback=callback)
        with self.store.connection() as db:
            db.execute("UPDATE telegram_updates SET task_id=?,reply_draft=? WHERE update_id=?",
                       (task_id, draft, identifier))
        return {"task_id": task_id, "reply_draft": None if automatic else draft}

    def decide(self, command, argument, tasks):
        from .panel import ApprovalDecision, ApprovalStale

        approval_id, _, confirmation = argument.strip().partition(" ")
        for task in tasks:
            approval = next((a for a in self.worker.approvals(task["id"]) if a["approval_id"] == approval_id), None)
            if approval is not None:
                break
        else:
            raise PermissionError("Ожидающее действие своей задачи не найдено")
        if approval["name"] not in {"read_file", "list_dir", "search", "repo_map", "find_code", "write_file", "edit_file"}:
            raise PermissionError("Это действие можно обработать только в панели")
        action = json.dumps({"name": approval["name"], "arguments": approval["arguments"]}, ensure_ascii=False, sort_keys=True)
        if len(action) > 2800 or scan(action):
            raise PermissionError("Просмотрите точное действие в локальной панели")
        digest = hashlib.sha256((command + approval_id + action).encode()).hexdigest()[:12]
        if not hmac.compare_digest(confirmation, digest):
            choice = "a" if command == "/approve" else "r"
            return f"Действие: {action}\nДля подтверждения повторите: {command} {approval_id} {digest}", f"{choice}:{approval_id}:{digest}"
        try:
            decided = self.worker.decide(task["id"], ApprovalDecision(approval_id=approval_id, approved=command == "/approve"))
        except ApprovalStale as error:
            raise ValueError("Разрешение устарело, проверьте действие заново") from error
        return ("Решение принято." if decided else "Действие больше не ожидает решения."), None

    def collect_ready(self, *, client=None):
        with self.store.connection() as db:
            rows = db.execute("SELECT * FROM telegram_updates WHERE task_id IS NOT NULL AND result_draft IS NULL").fetchall()
        count = 0
        for row in rows:
            task = self.store.task(row["task_id"])
            configured = bool(self.cfg.owner_id is not None or self.cfg.allowed_ids)
            if configured:
                address = self.comm.contact(row["contact_id"])["address"]
                if not self.cfg.owner_id or address != recipient_key(self.cfg.owner_id):
                    continue
            if configured and task["status"] == "awaiting_approval":
                with self.store.connection() as db:
                    first = db.execute("INSERT OR IGNORE INTO settings VALUES(?,?)",
                                       ("telegram_wait:" + task["id"], "1")).rowcount
                if first and not deliver_owner(self.cfg, self.store, self.comm, row["contact_id"], "notice",
                                               [(task["id"], task["status"])], client=client):
                    self.comm.draft(row["contact_id"], "Задача " + task["id"] + " ждёт подтверждения.")
            if task["status"] in {"queued", "running", "awaiting_approval", "cancel_requested"}:
                continue
            with self.store.connection() as db:
                if not db.execute("UPDATE telegram_updates SET result_draft='reserved' WHERE update_id=? "
                                  "AND result_draft IS NULL", (row["update_id"],)).rowcount:
                    continue
            project = self.worker.projects.show(task["project_id"]) if task["project_id"] else None
            private = project and project["privacy"] != "open"
            if configured:
                automatic = deliver_owner(self.cfg, self.store, self.comm, row["contact_id"], "notice",
                                          [(task["id"], task["status"])], client=client)
                draft = "auto" if automatic else self.comm.draft(row["contact_id"], "Задача " + task["id"] + " · " + task["status"])
            elif task["kind"] == "image" and task["status"] == "done" and not private:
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

    def poll_loop(self):
        while not self.worker.stop_event.is_set():
            try:
                self.poll_once()
            except (RuntimeError, ValueError, PermissionError):
                logging.getLogger(__name__).warning("Telegram: не удалось выполнить опрос")
            self.worker.stop_event.wait(3)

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
                                         "limit": 10, "allowed_updates": ["message", "callback_query"]}, timeout=10)
            response.raise_for_status()
            data = response.json()
            if not data.get("ok") or not isinstance(data.get("result"), list):
                raise ValueError("Неверный ответ Telegram")
            count = 0
            for update in data["result"][:10]:
                try:
                    self.dispatch(update, client=client)
                    count += 1
                except (PermissionError, ValueError, KeyError):
                    pass
                with self.store.connection() as db:
                    db.execute("INSERT OR REPLACE INTO settings VALUES('telegram_offset',?)",
                               (str(int(update["update_id"]) + 1),))
            self.collect_ready(client=client)
            return count
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            raise RuntimeError("Не удалось прочитать Telegram updates; секретные детали скрыты") from None
        finally:
            if owns:
                client.close()
