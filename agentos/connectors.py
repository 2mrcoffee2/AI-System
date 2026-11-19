"""Транспорт Telegram, SMTP и чтение отписок IMAP; доступ только через Outbox."""

from __future__ import annotations

import imaplib
import logging
import os
import re
import smtplib
from email.message import EmailMessage
from email.parser import BytesParser
from email.policy import default
from email.utils import parseaddr

import httpx

from .communications import CommStore

_PERMIT = object()


class TelegramLogFilter(logging.Filter):
    """Telegram включает токен в URL: его нельзя оставлять даже в HTTP-логах."""

    def filter(self, record):
        record.msg = re.sub(r"(https://api\.telegram\.org/bot)[^/\s]+", r"\1[скрыто]", record.getMessage())
        record.args = ()
        return True


logging.getLogger("httpx").addFilter(TelegramLogFilter())


class TelegramTransport:
    def __init__(self, client: httpx.Client | None = None, resolve_address=None):
        self.client = client
        self.resolve_address = resolve_address

    def address(self, value):
        if not value.startswith("bot:"):
            return value
        if self.resolve_address is None or (address := self.resolve_address(value)) is None:
            raise PermissionError("Получатель бота больше не разрешён")
        return str(address)

    def _send(self, address: str, body: str, permit: object, *, callback: str | None = None) -> None:
        if permit is not _PERMIT:
            raise PermissionError("Отправка возможна только через Outbox")
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        if not token:
            raise ValueError("Не задан TELEGRAM_BOT_TOKEN в .env")
        client = self.client or httpx.Client(trust_env=False, follow_redirects=False)
        try:
            payload = {"chat_id": self.address(address), "text": body}
            if callback:
                payload["reply_markup"] = {"inline_keyboard": [[{"text": "Подтвердить решение", "callback_data": callback}]]}
            response = client.post(f"https://api.telegram.org/bot{token}/sendMessage", json=payload, timeout=20)
            if response.status_code >= 400 or not response.json().get("ok"):
                raise RuntimeError(f"Telegram вернул HTTP {response.status_code}")
        except httpx.HTTPError as error:
            raise RuntimeError(f"Сбой Telegram: {type(error).__name__}") from None
        finally:
            if self.client is None:
                client.close()

    def _send_photo(self, address, image, caption, permit):
        if permit is not _PERMIT:
            raise PermissionError("Отправка возможна только через Outbox")
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        if not token:
            raise ValueError("Не задан TELEGRAM_BOT_TOKEN в .env")
        client = self.client or httpx.Client(trust_env=False, follow_redirects=False)
        try:
            response = client.post(f"https://api.telegram.org/bot{token}/sendPhoto",
                                   data={"chat_id": self.address(address), "caption": caption},
                                   files={"photo": ("image.png", image, "image/png")}, timeout=30)
            if response.status_code >= 400 or not response.json().get("ok"):
                raise RuntimeError(f"Telegram вернул HTTP {response.status_code}")
        except httpx.HTTPError as error:
            raise RuntimeError(f"Сбой Telegram: {type(error).__name__}") from None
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
