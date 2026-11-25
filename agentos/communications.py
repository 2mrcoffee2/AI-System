"""Отдельная локальная БД контактов, шаблонов и истории сообщений."""

from __future__ import annotations

import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path


def _now() -> str:
    return datetime.now(UTC).isoformat()


class CommStore:
    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS contacts(
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, channel TEXT NOT NULL,
                    address TEXT NOT NULL, consented_at TEXT NOT NULL,
                    consent_source TEXT NOT NULL, unsubscribed_at TEXT,
                    UNIQUE(channel,address));
                CREATE TABLE IF NOT EXISTS templates(
                    name TEXT PRIMARY KEY, body TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS drafts(
                    id TEXT PRIMARY KEY, contact_id TEXT NOT NULL REFERENCES contacts(id),
                    body TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS history(
                    id TEXT PRIMARY KEY, draft_id TEXT NOT NULL REFERENCES drafts(id),
                    contact_id TEXT NOT NULL REFERENCES contacts(id),
                    timestamp TEXT NOT NULL, status TEXT NOT NULL,
                    body_sha256 TEXT NOT NULL, error TEXT);
                CREATE INDEX IF NOT EXISTS history_contact_time
                    ON history(contact_id,timestamp);
                CREATE TABLE IF NOT EXISTS draft_media(
                    draft_id TEXT PRIMARY KEY REFERENCES drafts(id) ON DELETE CASCADE,
                    png BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS draft_buttons(
                    draft_id TEXT PRIMARY KEY REFERENCES drafts(id) ON DELETE CASCADE,
                    callback TEXT NOT NULL);
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def add_contact(self, name: str, channel: str, address: str,
                    consented_at: str, consent_source: str) -> str:
        if not name.strip() or not consented_at.strip() or not consent_source.strip():
            raise ValueError("Нужны имя, дата и источник согласия получателя")
        if channel not in {"email", "telegram"}:
            raise ValueError("Поддерживаются email и telegram")
        if channel == "email" and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", address):
            raise ValueError("Некорректный email")
        if channel == "telegram" and not re.fullmatch(r"(?:-?[0-9]{4,20}|bot:[0-9a-f]{64})", address):
            raise ValueError("Telegram требует числовой chat_id")
        try:
            datetime.fromisoformat(consented_at)
        except ValueError as error:
            raise ValueError("Дата согласия должна быть в ISO-формате") from error
        identifier = uuid.uuid4().hex
        with self.connection() as db:
            db.execute("INSERT INTO contacts VALUES(?,?,?,?,?,?,NULL)",
                       (identifier, name.strip(), channel, address, consented_at, consent_source))
        return identifier

    def contact(self, identifier: str) -> dict:
        with self.connection() as db:
            row = db.execute("SELECT * FROM contacts WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise KeyError(identifier)
        return dict(row)

    def export_contact(self, identifier: str) -> dict:
        """Выдать все локальные сведения о контакте без сетевой отправки."""
        contact = self.contact(identifier)
        with self.connection() as db:
            drafts = [dict(row) for row in db.execute(
                "SELECT * FROM drafts WHERE contact_id=? ORDER BY created_at", (identifier,))]
            history = [dict(row) for row in db.execute(
                "SELECT * FROM history WHERE contact_id=? ORDER BY timestamp", (identifier,))]
        return {"contact": contact, "drafts": drafts, "history": history}

    def delete_contact(self, identifier: str) -> None:
        """Удалить контакт и связанные с ним черновики и историю одной транзакцией."""
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM contacts WHERE id=?", (identifier,)).fetchone() is None:
                raise KeyError(identifier)
            db.execute("DELETE FROM history WHERE contact_id=?", (identifier,))
            db.execute("DELETE FROM drafts WHERE contact_id=?", (identifier,))
            db.execute("DELETE FROM contacts WHERE id=?", (identifier,))

    def unsubscribe(self, identifier: str) -> None:
        with self.connection() as db:
            if not db.execute("UPDATE contacts SET unsubscribed_at=? WHERE id=?",
                              (_now(), identifier)).rowcount:
                raise KeyError(identifier)

    def save_template(self, name: str, body: str) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", name) or not body.strip():
            raise ValueError("Нужно непустое содержимое и короткое латинское имя шаблона")
        with self.connection() as db:
            db.execute("""INSERT INTO templates VALUES(?,?,?)
                ON CONFLICT(name) DO UPDATE SET body=excluded.body,updated_at=excluded.updated_at""",
                       (name, body, _now()))

    def template(self, name: str) -> str:
        with self.connection() as db:
            row = db.execute("SELECT body FROM templates WHERE name=?", (name,)).fetchone()
        if row is None:
            raise KeyError(name)
        return row["body"]

    def draft(self, contact_id: str, body: str, *, callback: str | None = None) -> str:
        contact = self.contact(contact_id)
        if contact["unsubscribed_at"]:
            raise ValueError("Получатель отписался")
        if not body.strip():
            raise ValueError("Пустой черновик")
        identifier = uuid.uuid4().hex
        with self.connection() as db:
            db.execute("INSERT INTO drafts VALUES(?,?,?,?,?)",
                       (identifier, contact_id, body, "draft", _now()))
            if callback is not None:
                db.execute("INSERT INTO draft_buttons VALUES(?,?)", (identifier, callback))
        return identifier

    def get_draft(self, identifier: str) -> dict:
        with self.connection() as db:
            row = db.execute("SELECT * FROM drafts WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise KeyError(identifier)
        return dict(row)
