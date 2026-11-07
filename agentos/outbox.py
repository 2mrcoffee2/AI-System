"""Единственный путь отправки: предпросмотр, человек, лимиты, журнал."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.parser import BytesParser
from email.policy import default
from email.utils import parseaddr
import hashlib
import imaplib
import os
import smtplib
import uuid

import httpx

from .communications import CommStore, _now


_PERMIT = object()


class TelegramTransport:
    def __init__(self, client: httpx.Client | None = None):
        self.client = client

    def _send(self, address: str, body: str, permit: object) -> None:
        if permit is not _PERMIT:
            raise PermissionError("Отправка возможна только через Outbox")
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        if not token:
            raise ValueError("Не задан TELEGRAM_BOT_TOKEN в .env")
        client = self.client or httpx.Client()
        try:
            response = client.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": address, "text": body}, timeout=20)
            if response.status_code >= 400 or not response.json().get("ok"):
                raise RuntimeError(f"Telegram вернул HTTP {response.status_code}")
        except httpx.HTTPError as error:
            raise RuntimeError(f"Сбой Telegram: {type(error).__name__}") from error
        finally:
            if self.client is None:
                client.close()


class EmailTransport:
    def __init__(self, smtp_factory=smtplib.SMTP_SSL):
        self.smtp_factory = smtp_factory

    def _send(self, address: str, body: str, permit: object) -> None:
        if permit is not _PERMIT:
            raise PermissionError("Отправка возможна только через Outbox")
        host = os.environ.get("SMTP_HOST", "")
        user = os.environ.get("SMTP_USER", "")
        password = os.environ.get("SMTP_PASSWORD", "")
        if not host or not user or not password:
            raise ValueError("Укажите SMTP_HOST, SMTP_USER и SMTP_PASSWORD в .env")
        message = EmailMessage()
        message["From"] = user
        message["To"] = address
        message["Subject"] = "Сообщение"
        message.set_content(body)
        try:
            with self.smtp_factory(host, int(os.environ.get("SMTP_PORT", "465")), timeout=20) as smtp:
                smtp.login(user, password)
                smtp.send_message(message)
        except (smtplib.SMTPException, OSError) as error:
            raise RuntimeError(f"Сбой SMTP: {type(error).__name__}") from error


class Outbox:
    def __init__(self, store: CommStore, telegram: TelegramTransport | None = None,
                 email: EmailTransport | None = None, hourly_per_contact: int = 5,
                 daily_total: int = 30):
        self.store = store
        self.telegram = telegram or TelegramTransport()
        self.email = email or EmailTransport()
        self.hourly_per_contact = hourly_per_contact
        self.daily_total = daily_total

    def preview(self, draft_id: str) -> str:
        draft = self.store.get_draft(draft_id)
        contact = self.store.contact(draft["contact_id"])
        return (f"Канал: {contact['channel']}\nАдрес: {contact['address']}\n"
                f"Получатель: {contact['name']}\n\n{draft['body']}")

    def _check_limits(self, db, contact_id: str) -> None:
        hour = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        day = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        statuses = ("sending", "sent")
        per_contact = db.execute("""SELECT count(*) FROM history WHERE contact_id=?
            AND timestamp>=? AND status IN (?,?)""", (contact_id, hour, *statuses)).fetchone()[0]
        total = db.execute("""SELECT count(*) FROM history WHERE timestamp>=?
            AND status IN (?,?)""", (day, *statuses)).fetchone()[0]
        if per_contact >= self.hourly_per_contact or total >= self.daily_total:
            raise ValueError("Лимит частоты сообщений исчерпан")

    def send(self, draft_id: str, confirm) -> str:
        """Отправить один черновик после подтверждения точного предпросмотра."""
        if confirm is None:
            raise PermissionError("Нужно подтверждение человека")
        draft = self.store.get_draft(draft_id)
        contact = self.store.contact(draft["contact_id"])
        if draft["status"] != "draft" or contact["unsubscribed_at"]:
            raise ValueError("Черновик уже обработан или получатель отписался")
        text = self.preview(draft_id)
        if not confirm(text):
            self._record(draft_id, contact["id"], draft["body"], "declined")
            raise PermissionError("Отправка отклонена человеком")
        delivery_id = uuid.uuid4().hex
        digest = hashlib.sha256(draft["body"].encode("utf-8")).hexdigest()
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status FROM drafts WHERE id=?", (draft_id,)).fetchone()
            latest = db.execute("SELECT channel,address,unsubscribed_at FROM contacts WHERE id=?",
                                (contact["id"],)).fetchone()
            if (row is None or row["status"] != "draft" or latest is None
                    or latest["unsubscribed_at"] or latest["channel"] != contact["channel"]
                    or latest["address"] != contact["address"]):
                raise ValueError("Черновик изменился или получатель отписался")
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

    def _record(self, draft_id: str, contact_id: str, body: str, status: str) -> None:
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        with self.store.connection() as db:
            db.execute("INSERT INTO history VALUES(?,?,?,?,?,?,NULL)",
                       (uuid.uuid4().hex, draft_id, contact_id, _now(), status, digest))


def sync_email_unsubscribes(store: CommStore, imap_factory=imaplib.IMAP4_SSL) -> int:
    """Прочитать письма с темой unsubscribe и отметить отправителей как отписавшихся."""
    host = os.environ.get("IMAP_HOST", "")
    user = os.environ.get("IMAP_USER", "")
    password = os.environ.get("IMAP_PASSWORD", "")
    if not host or not user or not password:
        raise ValueError("Укажите IMAP_HOST, IMAP_USER и IMAP_PASSWORD в .env")
    count = 0
    with imap_factory(host, int(os.environ.get("IMAP_PORT", "993"))) as mailbox:
        mailbox.login(user, password)
        mailbox.select("INBOX", readonly=True)
        status, ids = mailbox.search(None, "UNSEEN")
        if status != "OK":
            raise RuntimeError("IMAP не вернул список писем")
        for identifier in ids[0].split():
            status, rows = mailbox.fetch(identifier, "(RFC822)")
            if status != "OK":
                continue
            payload = next((item[1] for item in rows if isinstance(item, tuple)), None)
            if payload is None:
                continue
            message = BytesParser(policy=default).parsebytes(payload)
            subject = str(message.get("Subject", "")).casefold()
            if "unsubscribe" not in subject and "отписаться" not in subject:
                continue
            address = parseaddr(str(message.get("From", "")))[1].casefold()
            with store.connection() as db:
                rows = db.execute("SELECT id FROM contacts WHERE channel='email' AND lower(address)=?",
                                  (address,)).fetchall()
            for row in rows:
                store.unsubscribe(row["id"])
                count += 1
    return count
