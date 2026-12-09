"""Telegram проверяется через MockTransport, без polling и отправок в сеть."""

import logging
from io import BytesIO

import httpx
import pytest
from PIL import Image

from agentos.core.config import Config
from agentos.integrations.communications import CommStore
from agentos.integrations.connectors import _PERMIT, TelegramTransport
from agentos.integrations.outbox import Outbox
from agentos.integrations.telegram_bot import TelegramBot
from agentos.panel.worker import PanelWorker


def worker(tmp_path):
    cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}},
        "telegram": {"enabled": True, "allowed_users": [1001], "allowed_chats": [2001], "role": "coder"}})
    return PanelWorker(type("Router", (), {"cfg": cfg})(), tmp_path)


def update(identifier=1, text="Привет", user=1001, chat=2001):
    return {"update_id": identifier, "message": {"from": {"id": user}, "chat": {"id": chat}, "text": text}}


@pytest.mark.security
def test_bot_deny_defaults_and_bind_explicit_chat_not_task_id(tmp_path):
    app = worker(tmp_path)
    bot = TelegramBot(app)
    with pytest.raises(PermissionError):
        bot.dispatch(update(user=9999))
    with pytest.raises(PermissionError):
        bot.dispatch(update(chat=9999))
    result = bot.dispatch(update())
    task = app.store.task(result["task_id"])
    assert task["chat_id"] != task["id"] and task["chat_id"] != "2001"
    assert task["kind"] == "chat"
    assert bot.dispatch(update())["task_id"] == task["id"]
    other = bot.dispatch(update(2, "/cancel " + task["id"]))
    assert app.store.task(task["id"])["status"] == "cancelled"
    assert bot.comm.get_draft(other["reply_draft"])["status"] == "draft"
    with pytest.raises(ValueError):
        bot.dispatch(update(3, "x" * 4001))
    with pytest.raises(ValueError):
        bot.dispatch(update(4, "123456789:" + "a" * 35))
    app.router.cfg.telegram.enabled = False
    with pytest.raises(PermissionError):
        bot.dispatch(update(5))


def test_bot_fake_poll_uses_correct_env_and_no_implicit_send(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "synthetic-telegram-token")
    monkeypatch.setenv("AGENTOS_PANEL_TOKEN", "different-panel-token")
    bot, calls = TelegramBot(worker(tmp_path)), []
    def transport(request):
        calls.append(request)
        return httpx.Response(200, json={"ok": True, "result": [update()]})
    caplog.set_level(logging.INFO, logger="httpx")
    client = httpx.Client(transport=httpx.MockTransport(transport))
    assert bot.poll_once(client) == 1
    assert str(calls[0].url).endswith("/botsynthetic-telegram-token/getUpdates")
    assert len(calls) == 1
    assert "synthetic-telegram-token" not in caplog.text
    assert "different-panel-token" not in caplog.text
    assert "[скрыто]" in caplog.text
    assert bot.poll_once(client) == 1
    with bot.store.connection() as db:
        assert db.execute("SELECT count(*) FROM tasks").fetchone()[0] == 1


@pytest.mark.security
def test_photo_outbox_exact_hash_confirmation_and_mock_api(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "synthetic-secret")
    store = CommStore(tmp_path / "communications.sqlite")
    contact = store.add_contact("test", "telegram", "2001", "2026-11-17", "test")
    image = BytesIO()
    Image.new("RGB", (8, 8)).save(image, format="PNG")
    requests = []
    def transport(request):
        requests.append(request)
        return httpx.Response(200, json={"ok": True})
    caplog.set_level(logging.INFO, logger="httpx")
    outbox = Outbox(store, telegram=TelegramTransport(httpx.Client(transport=httpx.MockTransport(transport))))
    draft = outbox.draft_image(contact, "Вымышленный персонаж", image.getvalue())
    assert "SHA256" in outbox.preview(draft)
    assert outbox.send(draft) == "dry-run"
    assert not requests
    with pytest.raises(PermissionError):
        outbox.send(draft, dry_run=False)
    outbox.send(draft, confirm=lambda _text, code: code, dry_run=False)
    assert len(requests) == 1 and requests[0].url.path.endswith("/sendPhoto")
    assert "synthetic-secret" not in caplog.text
    with pytest.raises(ValueError):
        outbox.send(draft, confirm=lambda _text, code: code, dry_run=False)
    changed = outbox.draft_image(contact, "Ещё", image.getvalue())
    def modify(_text, code):
        with store.connection() as db:
            db.execute("DELETE FROM draft_media WHERE draft_id=?", (changed,))
        return code
    with pytest.raises(ValueError):
        outbox.send(changed, confirm=modify, dry_run=False)
    assert len(requests) == 1


def test_transport_hides_token_in_exception_chain(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "synthetic-secret")
    def broken(request):
        raise httpx.ConnectError("URL " + str(request.url))
    transport = TelegramTransport(httpx.Client(transport=httpx.MockTransport(broken)))
    with pytest.raises(RuntimeError) as captured:
        transport._send("2001", "test", _PERMIT)
    assert "synthetic-secret" not in str(captured.value)
    assert captured.value.__suppress_context__
