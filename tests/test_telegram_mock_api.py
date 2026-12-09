"""T19.13: Telegram на подставном Bot API — только черновики, согласие, dry-run, токен не утекает, опрос по явной команде."""

import logging
import traceback
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from agentos import cli
from agentos.core.config import Config
from agentos.integrations.communications import CommStore
from agentos.integrations.connectors import TelegramTransport
from agentos.integrations.outbox import Outbox
from agentos.integrations.telegram_bot import TelegramBot
from agentos.panel.app import create_app
from agentos.panel.worker import PanelWorker
from tests.telegram_mock import MockBotAPI

TOKEN = "123456:SECRET-TOKEN-xyz"
pytestmark = pytest.mark.security


def config(enabled=True):
    return Config.model_validate({"roles": {"coder": {"model": "fake"}}, "telegram": {
        "enabled": enabled, "allowed_users": [1001], "allowed_chats": [2001], "role": "coder"}})


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    return MockBotAPI(TOKEN)


def bot(tmp_path, enabled=True):
    worker = PanelWorker(SimpleNamespace(cfg=config(enabled)), tmp_path)
    return TelegramBot(worker), worker


def message(identifier, text, user=1001, chat=2001):
    return {"update_id": identifier, "message": {"from": {"id": user}, "chat": {"id": chat}, "text": text}}


def outbox(tmp_path, api):
    return Outbox(CommStore(tmp_path / "communications.sqlite"), telegram=TelegramTransport(api.client()))


def drafts(tmp_path):
    with CommStore(tmp_path / "communications.sqlite").connection() as db:
        return [dict(row) for row in db.execute("SELECT * FROM drafts")]


# ---------- 1. Только черновики ----------

def test_poll_and_results_create_drafts_never_messages(tmp_path, api):
    telegram, worker = bot(tmp_path)
    api.updates = [message(1, "Привет"), message(2, "/help"), message(3, "чужой", user=9999),
                   message(4, "чужой чат", chat=7777)]
    assert telegram.poll_once(client=api.client()) == 2
    assert api.calls == ["getUpdates"] and api.sent == []
    assert len(drafts(tmp_path)) == 2 and {item["status"] for item in drafts(tmp_path)} == {"draft"}
    with worker.store.connection() as db:
        task = db.execute("SELECT task_id FROM telegram_updates WHERE task_id IS NOT NULL").fetchone()["task_id"]
    worker.store.transition(task, "running")
    worker.store.transition(task, "done")
    assert telegram.collect_ready() == 1
    assert len(drafts(tmp_path)) == 3 and api.sent == []  # результат — тоже черновик
    # Повторный опрос: offset продвинут, старые обновления не обрабатываются заново.
    assert telegram.poll_once(client=api.client()) == 0 and len(drafts(tmp_path)) == 3


def test_bot_has_no_send_path():
    import inspect

    source = inspect.getsource(TelegramBot)
    assert ".send(" not in source and "_send" not in source and "sendMessage" not in source


# ---------- 2. Согласие ----------

def test_unknown_sender_gets_no_contact_and_no_draft(tmp_path, api):
    telegram, _ = bot(tmp_path)
    api.updates = [message(1, "Привет", user=9999), message(2, "Привет", chat=7777)]
    assert telegram.poll_once(client=api.client()) == 0
    with CommStore(tmp_path / "communications.sqlite").connection() as db:
        assert db.execute("SELECT count(*) FROM contacts").fetchone()[0] == 0
    assert drafts(tmp_path) == []


def test_send_requires_recorded_consent_and_no_unsubscribe(tmp_path, api):
    box = outbox(tmp_path, api)
    contact = box.store.add_contact("Анна", "telegram", "2001", "2026-01-01T10:00:00+00:00", "форма на сайте")
    draft = box.store.draft(contact, "Готово")
    with box.store.connection() as db:
        db.execute("UPDATE contacts SET consent_source='' WHERE id=?", (contact,))
    with pytest.raises(PermissionError, match="согласи"):
        box.send(draft)
    with pytest.raises(PermissionError, match="согласи"):
        box.send(draft, lambda text, code: code, dry_run=False)
    with box.store.connection() as db:
        db.execute("UPDATE contacts SET consent_source='форма', consented_at='2999-01-01T00:00:00+00:00' WHERE id=?",
                   (contact,))
    with pytest.raises(PermissionError, match="согласи"):
        box.send(draft)  # согласие из будущего — не согласие
    with box.store.connection() as db:
        db.execute("UPDATE contacts SET consented_at='2026-01-01T10:00:00+00:00', "
                   "unsubscribed_at='2026-11-19T11:00:00+00:00' WHERE id=?", (contact,))
    with pytest.raises(ValueError, match="отписался"):
        box.send(draft, lambda text, code: code, dry_run=False)
    assert api.sent == []
    with pytest.raises(ValueError, match="согласия"):
        box.store.add_contact("Без согласия", "telegram", "2002", "", "")


# ---------- 3. Dry-run по умолчанию ----------

def test_dry_run_by_default_and_live_only_with_exact_code(tmp_path, api):
    box = outbox(tmp_path, api)
    contact = box.store.add_contact("Анна", "telegram", "2001", "2026-01-01T10:00:00+00:00", "форма")
    draft = box.store.draft(contact, "Готово: кадр 7")
    assert box.send(draft) == "dry-run" and api.sent == []
    with pytest.raises(PermissionError):
        box.send(draft, dry_run=False)  # без подтверждения человека
    with pytest.raises(PermissionError, match="отклонена"):
        box.send(draft, lambda text, code: "000000000000", dry_run=False)
    assert api.sent == []
    shown = {}

    def human(text, code):
        shown["text"] = text
        return code

    box.send(draft, human, dry_run=False)
    assert api.sent == [{"method": "sendMessage", "chat_id": "2001", "text": "Готово: кадр 7"}]
    assert "Адрес: 2001" in shown["text"] and "Готово: кадр 7" in shown["text"]
    with pytest.raises(ValueError):
        box.send(draft, human, dry_run=False)  # повтор того же черновика не отправляется
    assert len(api.sent) == 1


def test_cli_send_is_dry_run_without_live_flag(tmp_path, api, monkeypatch, capsys):
    monkeypatch.setenv("AGENTOS_DATA", str(tmp_path))
    store = CommStore(tmp_path / "communications.sqlite")
    contact = store.add_contact("Анна", "telegram", "2001", "2026-01-01T10:00:00+00:00", "форма")
    draft = store.draft(contact, "Готово")
    # Любой выход в сеть из CLI без --live — ошибка теста.
    monkeypatch.setattr(httpx.Client, "send", lambda *a, **k: (_ for _ in ()).throw(AssertionError("сеть")))
    args = SimpleNamespace(message_action="send", draft_id=draft, live=False)
    assert cli.cmd_message(SimpleNamespace(cfg=config()), args) == 0
    out = capsys.readouterr().out
    assert out.rstrip().endswith("dry-run") and "Адрес: 2001" in out  # предпросмотр и имитация
    with store.connection() as db:
        assert [row[0] for row in db.execute("SELECT status FROM history")] == ["dry_run"]
        assert db.execute("SELECT status FROM drafts WHERE id=?", (draft,)).fetchone()[0] == "draft"


# ---------- 4. Токен не попадает в журналы, ошибки и базу ----------

@pytest.mark.parametrize("failure", [None, "http500", "connect"])
def test_token_never_in_logs_errors_or_db(tmp_path, api, caplog, failure):
    caplog.set_level(logging.DEBUG)
    telegram, _ = bot(tmp_path)
    api.updates = [message(1, "Привет")]
    api.fail = failure
    errors = []
    try:
        telegram.poll_once(client=api.client())
    except Exception as error:  # noqa: BLE001 — проверяем весь текст ошибки
        errors.append("".join(traceback.format_exception(error)))
    box = outbox(tmp_path, api)
    contact = box.store.add_contact("Анна", "telegram", "2002", "2026-01-01T10:00:00+00:00", "форма")
    draft = box.store.draft(contact, "Ответ")
    try:
        box.send(draft, lambda text, code: code, dry_run=False)
    except Exception as error:  # noqa: BLE001
        errors.append("".join(traceback.format_exception(error)))
    if failure:
        assert len(errors) == 2
    assert "SECRET-TOKEN" not in caplog.text
    for text in errors:
        assert "SECRET-TOKEN" not in text and "123456:" not in text
    for path in Path(tmp_path).rglob("*"):
        if path.is_file():
            assert b"SECRET-TOKEN" not in path.read_bytes(), path


# ---------- 5. Опрос только по явной команде ----------

def test_polling_never_starts_by_itself(tmp_path, api, monkeypatch):
    seen = []
    original = httpx.Client.send

    def guard(self, request, **kwargs):
        if request.url.host == "api.telegram.org":
            seen.append(str(request.url.path).split("/")[-1])
        return original(self, request, **kwargs)

    monkeypatch.setattr(httpx.Client, "send", guard)
    cfg = config()
    app = create_app(SimpleNamespace(cfg=cfg), tmp_path / "data", token="t")
    worker = app.state.worker
    worker.start()
    try:
        from fastapi.testclient import TestClient

        client = TestClient(app)
        assert client.get("/", headers={"Host": "localhost"}).status_code == 200
    finally:
        worker.stop()
    assert seen == []


def test_poll_refused_when_disabled_or_not_confirmed(tmp_path, api, monkeypatch):
    telegram, _ = bot(tmp_path, enabled=False)
    with pytest.raises(PermissionError, match="выключен"):
        telegram.poll_once(client=api.client())
    assert api.calls == []
    monkeypatch.setenv("AGENTOS_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False, raising=False)
    with pytest.raises(PermissionError, match="не подтверждено"):
        cli.cmd_bot(SimpleNamespace(cfg=config()), SimpleNamespace(bot_action="poll-once"))
    assert api.calls == []
