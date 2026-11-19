"""Разрешённые автоответы владельцу и аудит без текста и адресов."""

import hashlib
import hmac
import os
import re

from .connectors import _PERMIT, TelegramTransport

STATUS = {
    "queued": "в очереди", "running": "выполняется", "awaiting_approval": "ждёт подтверждения",
    "cancel_requested": "отменяется", "cancelled": "отменена", "done": "завершена",
    "completed": "завершена", "error": "ошибка", "failed": "ошибка", "interrupted": "прервана",
    "verify_failed": "ошибка проверки", "unverified": "не проверена", "gave_up": "остановлена",
    "budget_steps": "лимит шагов", "budget_time": "лимит времени", "stuck": "остановлена",
    "context_exhausted": "лимит контекста", "paused": "на паузе", "pause_requested": "останавливается",
}


def owner_template(kind, items):
    rows = list(items)
    if any(not isinstance(identifier, str) or re.fullmatch(r"[0-9a-f]{32}", identifier) is None
           or not isinstance(status, str) or status not in STATUS for identifier, status in rows):
        return None
    if kind in {"status", "tasks"} and len(rows) <= 20:
        return "\n".join(f"Задача {identifier} · {STATUS[status]}" for identifier, status in rows) or "Задач нет."
    if kind == "accepted" and len(rows) == 1 and rows[0][1] == "queued":
        return f"Задача {rows[0][0]} принята в очередь."
    if kind == "cancel" and not rows:
        return "Отмена запрошена."
    if kind == "notice" and len(rows) == 1:
        identifier, status = rows[0]
        return f"Задача {identifier} · {STATUS[status]}."
    return None


def deliver_owner(cfg, store, comm, contact_id, kind, items=(), *, client=None):
    """Один узкий маршрут отправки. Получатель и тело определяются здесь."""
    if not (cfg.enabled and cfg.auto_reply_owner and cfg.owner_id in cfg.allowed_ids):
        return False
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        return False
    owner = str(cfg.owner_id)
    expected = "bot:" + hmac.new(token.encode(), owner.encode(), hashlib.sha256).hexdigest()
    contact = comm.contact(contact_id)
    if (contact["channel"] != "telegram" or contact["unsubscribed_at"]
            or not hmac.compare_digest(expected, contact["address"])):
        return False
    text = owner_template(kind, items)
    if text is None:
        return False
    digest = hashlib.sha256(text.encode()).hexdigest()
    with store.connection() as db:
        db.execute("INSERT INTO telegram_owner_audit(kind,body_sha256,timestamp,result) VALUES(?,?,?,'attempt')",
                   (kind, digest, store.now()))
        audit = db.execute("SELECT last_insert_rowid()").fetchone()[0]
    result = "sent"
    try:
        TelegramTransport(client)._send(owner, text, _PERMIT)
    except (RuntimeError, ValueError, OSError):
        result = "failed"
    with store.connection() as db:
        db.execute("UPDATE telegram_owner_audit SET result=? WHERE id=?", (result, audit))
    # Не создаём дубликат при неопределённом ответе транспорта.
    return True
