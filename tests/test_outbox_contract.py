"""Проверка подтверждений Outbox с локальным транспортом."""

import pytest

from agentos.integrations.communications import CommStore
from agentos.integrations.outbox import Outbox


class Transport:
    def __init__(self):
        self.calls = []

    def _send(self, *args):
        self.calls.append(args)


@pytest.mark.security
def test_outbox_recipient_cannot_change_during_confirmation(tmp_path):
    store = CommStore(tmp_path / "comm.sqlite")
    first = store.add_contact("first", "telegram", "12345", "2026-11-17", "test")
    second = store.add_contact("second", "telegram", "56789", "2026-11-17", "test")
    draft = store.draft(first, "test message")
    transport = Transport()
    outbox = Outbox(store, telegram=transport)
    def confirm(_preview, code):
        with store.connection() as db:
            db.execute("UPDATE drafts SET contact_id=? WHERE id=?", (second, draft))
        return code
    with pytest.raises(ValueError):
        outbox.send(draft, confirm=confirm, dry_run=False)
    assert transport.calls == []


def test_outbox_dry_run_confirmation_and_no_duplicate(tmp_path):
    store = CommStore(tmp_path / "comm.sqlite")
    contact = store.add_contact("test", "telegram", "12345", "2026-11-17", "test")
    draft = store.draft(contact, "test")
    transport = Transport()
    outbox = Outbox(store, telegram=transport)
    assert outbox.send(draft) == "dry-run"
    assert not transport.calls
    with pytest.raises(PermissionError):
        outbox.send(draft, dry_run=False)
    outbox.send(draft, confirm=lambda _text, code: code, dry_run=False)
    assert len(transport.calls) == 1
    with pytest.raises(ValueError):
        outbox.send(draft, confirm=lambda _text, code: code, dry_run=False)
    assert len(transport.calls) == 1
