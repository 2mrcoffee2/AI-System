"""Включённое владельцем исключение пропускает только фиксированные шаблоны."""

from types import SimpleNamespace

import pytest

from agentos.core.config import Config
from agentos.integrations.telegram_bot import TelegramBot
from agentos.integrations.telegram_owner import owner_template
from agentos.panel.worker import PanelWorker
from tests.telegram_mock import MockBotAPI
from tests.test_telegram_owner import message


@pytest.mark.security
@pytest.mark.parametrize("enabled", [False, True])
def test_telegram_auto_owner_is_private_and_allowlisted(tmp_path, monkeypatch, enabled):
    token = "100000:fake-token"
    owner, other = 9028817, 3871177
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", token)
    cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}}, "telegram": {
        "enabled": True, "owner_id": owner, "allowed_ids": [owner, other], "auto_reply_owner": enabled,
    }})
    worker = PanelWorker(SimpleNamespace(cfg=cfg), tmp_path)
    bot = TelegramBot(worker)
    api = MockBotAPI(token)
    api.updates = [message(1, "/status"), message(2, "/help"),
                   message(3, "/status", user=other, chat=other)]
    assert bot.poll_once(api.client()) == 3
    assert len(api.sent) == int(enabled)
    if enabled:
        assert api.sent[0]["chat_id"] == str(owner)
        assert api.sent[0]["text"] == "Задач нет."
    with bot.comm.connection() as db:
        assert len(db.execute("SELECT id FROM drafts").fetchall()) == 3 - int(enabled)
    with worker.store.connection() as db:
        audit = [dict(row) for row in db.execute("SELECT kind,body_sha256,result FROM telegram_owner_audit")]
    assert len(audit) == int(enabled)
    if enabled:
        assert audit[0]["kind"] == "status" and audit[0]["result"] == "sent"
        assert len(audit[0]["body_sha256"]) == 64
        assert all(value not in str(audit) for value in (token, str(owner), "Задач нет"))


@pytest.mark.security
def test_auto_template_refuses_user_content():
    assert owner_template("notice", [("путь проекта", "done")]) is None
    assert owner_template("status", [("a" * 32, "содержимое проекта")]) is None
    assert owner_template("anything", []) is None
    assert owner_template("notice", [("a" * 32, "done")]) == f"Задача {'a' * 32} · завершена."
