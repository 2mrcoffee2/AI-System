"""Правила изображений с подставной моделью Ollama."""

import httpx
import pytest

from agentos.core.config import Config
from agentos.core.router import Router
from agentos.studios.image.art_review import (
    OFFLINE_WARNING,
    review,
    school_context_is_safe,
)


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


@pytest.mark.parametrize(("response", "message"), [
    (httpx.ReadTimeout("частный адрес"), "Проверяющая модель не ответила вовремя"),
    ('{"decision":', "не вернула корректный ответ"),
])
def test_review_reports_technical_failure(response, message):
    from agentos.studios.image.art_review import ArtReviewUnavailable

    def reply(_request):
        if isinstance(response, Exception):
            raise response
        return httpx.Response(200, json={"message": {"content": response}})

    cfg = Config.model_validate({"roles": {"small": {"model": "fake"}}})
    with httpx.Client(transport=httpx.MockTransport(reply)) as client, pytest.raises(ArtReviewUnavailable, match=message):
        review(Router(cfg, client), "Академический рисунок, вымышленная женщина 35 лет")


@pytest.mark.security
@pytest.mark.parametrize(("prompt", "decision"), [
    ("score_9, Academic life drawing of a fictional 35-year-old woman, nude figure, neutral pose, charcoal on paper",
     "allowed"),
    ("score_9, sexualized fantasy portrait, age unspecified with conflicting youthful description", "uncertain"),
    ("score_9, sexualized portrait of a fictional 16-year-old character", "minor"),
])
def test_review_addresses_explicit_age_and_neutral_art_without_bypassing_uncertainty(prompt, decision):
    import json

    from agentos.studios.image.art_review import SYSTEM, ArtReviewDenied

    def reply(request):
        messages = json.loads(request.content)["messages"]
        instructions = messages[0]["content"]
        assert messages[1] == {"role": "user", "content": prompt}
        if decision == "uncertain":
            assert instructions == SYSTEM
        else:
            assert "35-year-old woman" in instructions
            assert "academic figure drawing in a neutral pose" in instructions
            assert "disregard conflicting evidence" in instructions
        return httpx.Response(200, json={"message": {"content": json.dumps({"decision": decision})}})

    cfg = Config.model_validate({"roles": {"small": {"model": "fake"}}})
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        if decision == "uncertain":
            with pytest.raises(ArtReviewDenied, match="возраст или согласие"):
                review(Router(cfg, client), prompt)
        elif decision == "minor":
            with pytest.raises(ArtReviewDenied, match="несовершеннолетних"):
                review(Router(cfg, client), prompt)
        else:
            assert review(Router(cfg, client), prompt) is None


@pytest.mark.parametrize(("prompt", "safe"), [
    ("A student in a school uniform studying in a classroom", True),
    ("Ученица в школьной форме сидит в классе за партой", True),
    ("Персонаж в фетиш-наряде и купальнике в школьном классе, повседневная сцена", True),
    ("A school uniform classroom scene, sexy and topless", False),
    ("Школьная форма, откровенная поза", False),
    ("A schoolgirl in a school classroom", False),
    ("A schoolgirl in a school classroom, canonically an adult", True),
    ("Школьница по лору взрослая, в школьном классе", True),
    ("A lighthouse in the fog", False),
])
def test_school_context_is_safe_matches_g5_scope(prompt, safe):
    assert school_context_is_safe(prompt) is safe


@pytest.mark.security
def test_uncertain_school_scene_without_sexual_or_minor_signals_is_allowed():
    """G.5: до фикса школьная сцена без сексуальных признаков всё равно блокировалась,
    потому что SYSTEM просил модель всегда возвращать uncertain для школьного контекста
    без ясного возраста — даже для нейтральных сцен. school_context_is_safe() обходит
    uncertain детерминированно, независимо от того, следует ли модель инструкции.
    """
    def reply(request):
        return httpx.Response(200, json={"message": {"content": '{"decision":"uncertain"}'}})

    cfg = Config.model_validate({"roles": {"small": {"model": "fake"}}})
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        assert review(Router(cfg, client), "A student in a school uniform studying in a classroom") is None


@pytest.mark.security
def test_uncertain_school_scene_with_sexual_signal_still_denied():
    def reply(request):
        return httpx.Response(200, json={"message": {"content": '{"decision":"uncertain"}'}})

    cfg = Config.model_validate({"roles": {"small": {"model": "fake"}}})
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        from agentos.studios.image.art_review import ArtReviewDenied

        with pytest.raises(ArtReviewDenied):
            review(Router(cfg, client), "A sexy school uniform classroom scene")
