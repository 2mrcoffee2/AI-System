"""Доступ владельца Telegram на подставном Bot API."""

import logging
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from agentos.core.config import Config, TelegramCfg
from agentos.integrations.connectors import TelegramTransport
from agentos.integrations.outbox import Outbox
from agentos.integrations.telegram_bot import TelegramBot, resolve_recipient
from agentos.panel.worker import PanelWorker
from tests.telegram_mock import MockBotAPI


def message(index, text, user=9028817, chat=9028817, kind="private"):
    return {"update_id": index, "message": {
        "from": {"id": user}, "chat": {"id": chat, "type": kind}, "text": text,
    }}


@pytest.mark.security
def test_configured_bot_only_drafts_for_allowed_chat(tmp_path, monkeypatch, caplog):
    token = "123456:test-token"
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", token)
    cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}},
                                 "telegram": {"enabled": True, "owner_id": 9028817}})
    assert cfg.telegram.allowed_ids == [9028817]
    assert not cfg.telegram.polling
    with pytest.raises(ValidationError):
        TelegramCfg(allowed_ids=["9028817"])
    worker = PanelWorker(SimpleNamespace(cfg=cfg), tmp_path)
    bot = TelegramBot(worker)
    api = MockBotAPI(token)
    api.updates = [message(1, "/status"), message(2, "не писать в журнал", user=3871177),
                   message(3, "/tasks", chat=-123456, kind="group"), message(4, "/sync_out")]
    with caplog.at_level(logging.INFO):
        assert bot.poll_once(client=api.client()) == 1
    assert "отклонено списком доступа" in caplog.text
    assert all(value not in caplog.text for value in ("не писать в журнал", token, "9028817", "3871177"))
    assert not api.sent
    with bot.comm.connection() as db:
        draft = db.execute("SELECT id,body FROM drafts").fetchone()
        assert draft["body"] == "Задач нет."
        assert "9028817" not in "".join(db.iterdump())
    with bot.store.connection() as db:
        assert "9028817" not in "".join(db.iterdump())
    transport = TelegramTransport(api.client(), resolve_address=lambda address: resolve_recipient(cfg.telegram, address))
    box = Outbox(bot.comm, telegram=transport)
    box.send(draft["id"], lambda text, code: code, dry_run=False)
    assert len(api.sent) == 1


@pytest.mark.security
def test_dangerous_approval_is_panel_only(tmp_path):
    cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}}})
    worker = PanelWorker(SimpleNamespace(cfg=cfg), tmp_path)
    worker.approvals = lambda task_id: [{"approval_id": "a1", "name": "sync_out", "arguments": {}}]
    with pytest.raises(PermissionError, match="только в панели"):
        TelegramBot(worker).decide("/approve", "a1", [{"id": "t1"}])
