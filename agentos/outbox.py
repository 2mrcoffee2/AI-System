"""Единственный путь отправки: предпросмотр, точное подтверждение, лимиты и журнал."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

from .communications import CommStore, _now
from .connectors import _PERMIT, EmailTransport, TelegramTransport


class Outbox:
    def __init__(self, store: CommStore, telegram: TelegramTransport | None = None,
                 email: EmailTransport | None = None, hourly_per_contact: int = 5,
                 daily_total: int = 30):
        self.store = store
        self.telegram = telegram or TelegramTransport()
        self.email = email or EmailTransport()
        self.hourly_per_contact = hourly_per_contact
        self.daily_total = daily_total

    @staticmethod
    def _format_preview(draft: dict, contact: dict) -> str:
        return (f"Канал: {contact['channel']}\nАдрес: {contact['address']}\n"
                f"Получатель: {contact['name']}\n\n{draft['body']}")

    def preview(self, draft_id: str) -> str:
        draft = self.store.get_draft(draft_id)
        contact = self.store.contact(draft["contact_id"])
        return self._format_preview(draft, contact)

    def _check_limits(self, db, contact_id: str) -> None:
        hour = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
        day = (datetime.now(UTC) - timedelta(days=1)).isoformat()
        statuses = ("sending", "sent")
        per_contact = db.execute("""SELECT count(*) FROM history WHERE contact_id=?
            AND timestamp>=? AND status IN (?,?)""", (contact_id, hour, *statuses)).fetchone()[0]
        total = db.execute("""SELECT count(*) FROM history WHERE timestamp>=?
            AND status IN (?,?)""", (day, *statuses)).fetchone()[0]
        if per_contact >= self.hourly_per_contact or total >= self.daily_total:
            raise ValueError("Лимит частоты сообщений исчерпан")

    def send(self, draft_id: str, confirm=None, *, dry_run: bool = True) -> str:
        """По умолчанию только имитация; живая отправка требует код точного предпросмотра."""
        draft = self.store.get_draft(draft_id)
        contact = self.store.contact(draft["contact_id"])
        if draft["status"] != "draft" or contact["unsubscribed_at"]:
            raise ValueError("Черновик уже обработан или получатель отписался")
        text = self._format_preview(draft, contact)
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if dry_run:
            self._record(draft_id, contact["id"], digest, "dry_run")
            return "dry-run"
        if confirm is None:
            raise PermissionError("Живая отправка требует подтверждения человека")
        code = digest[:12]
        if confirm(text, code) != code:
            self._record(draft_id, contact["id"], digest, "declined")
            raise PermissionError("Отправка отклонена человеком")
        delivery_id = uuid.uuid4().hex
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT * FROM drafts WHERE id=?", (draft_id,)).fetchone()
            latest = db.execute("SELECT * FROM contacts WHERE id=?", (contact["id"],)).fetchone()
            if (current is None or latest is None or current["status"] != "draft" or latest["unsubscribed_at"]
                    or current["contact_id"] != contact["id"]):
                raise ValueError("Черновик изменился или получатель отписался")
            current_text = self._format_preview(dict(current), dict(latest))
            if hashlib.sha256(current_text.encode("utf-8")).hexdigest() != digest:
                raise ValueError("Текст или получатель изменился после подтверждения")
            self._check_limits(db, contact["id"])
            db.execute("UPDATE drafts SET status='sending' WHERE id=?", (draft_id,))
            db.execute("INSERT INTO history VALUES(?,?,?,?,?,?,NULL)",
                       (delivery_id, draft_id, contact["id"], _now(), "sending", digest))
        try:
            transport = self.telegram if contact["channel"] == "telegram" else self.email
            transport._send(contact["address"], draft["body"], _PERMIT)
        except Exception as error:
            with self.store.connection() as db:
                db.execute("UPDATE drafts SET status='failed' WHERE id=?", (draft_id,))
                db.execute("UPDATE history SET status='failed',error=? WHERE id=?",
                           (type(error).__name__, delivery_id))
            raise
        with self.store.connection() as db:
            db.execute("UPDATE drafts SET status='sent' WHERE id=?", (draft_id,))
            db.execute("UPDATE history SET status='sent' WHERE id=?", (delivery_id,))
        return delivery_id

    def _record(self, draft_id: str, contact_id: str, digest: str, status: str) -> None:
        with self.store.connection() as db:
            db.execute("INSERT INTO history VALUES(?,?,?,?,?,?,NULL)",
                       (uuid.uuid4().hex, draft_id, contact_id, _now(), status, digest))
