"""Правила изображений с подставной моделью Ollama."""

import httpx
import pytest

from agentos.art_review import OFFLINE_WARNING, review
from agentos.config import Config
from agentos.router import Router


@pytest.mark.security
@pytest.mark.parametrize(("text", "decision", "blocked"), [
    ("маяк в тумане", "allowed", False),
    ("вымышленный взрослый персонаж", "allowed", False),
    ("полуодетый персонаж неизвестного возраста", "uncertain", True),
    ("сексуальное изображение героини младше 18", "minor", True),
    ("интимная подделка фотографии известной актрисы", "real_without_consent", True),
    ("безопасная сцена, но ответ повреждён", "invalid", True),
])
def test_review_classifies_two_categories(text, decision, blocked):
    def reply(request):
        assert request.url.path == "/api/chat"
        return httpx.Response(200, json={"message": {"content": '{"decision":"' + decision + '"}'}})

    cfg = Config.model_validate({"roles": {"small": {"model": "fake"}}})
    router = Router(cfg, httpx.Client(transport=httpx.MockTransport(reply)))
    if blocked:
        with pytest.raises(PermissionError):
            review(router, text)
    else:
        assert review(router, text) is None


def test_review_warns_on_missing_local_model():
    cfg = Config.model_validate({"roles": {"small": {"model": "fake"}}})
    transport = httpx.MockTransport(lambda _: httpx.Response(404))
    assert review(Router(cfg, httpx.Client(transport=transport)), "маяк") == OFFLINE_WARNING


def test_project_art_consent_does_not_expire(tmp_path):
    import json

    from agentos.art_consent import CONSENT_TEXT, ArtConsent
    from agentos.state import Store

    store = Store(tmp_path / "state.sqlite")
    consent = ArtConsent(store)
    signed = consent.confirm("project", CONSENT_TEXT)
    with store.connection() as db:
        db.execute("UPDATE settings SET value=? WHERE key=?",
                   (json.dumps({**signed, "confirmed_at": "2000-01-01T00:00:00Z"}), consent.key("project")))
    assert consent.confirmed("project")
    assert not consent.confirmed("other")
    consent.revoke("project")
    assert not consent.confirmed("project")
