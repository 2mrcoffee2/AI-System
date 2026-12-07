"""Передача 18+ от API до worker отдельно от согласия и проверки."""

import json

import pytest

from agentos.studios.image.art_review import ArtReviewDenied
from agentos.studios.image.comfyui import validate_art_content
from tests.test_panel_media import HEADERS, TestAdapter, finish
from tests.test_panel_media import panel as base_panel

image_panel = base_panel

ADULT = "photorealistic portrait of an original adult fictional actress"


@pytest.mark.parametrize(("mode", "prompt"), [(True, ADULT), (False, "lighthouse in fog")])
def test_mode_snapshot_reaches_worker(image_panel, mode, prompt):
    adapter = TestAdapter()
    app, client = image_panel({"local": adapter})
    created = client.post("/images/tasks", headers=HEADERS, json={
        "provider": "local", "prompt": prompt, "mature_mode": mode,
    })
    assert created.status_code == 201
    task = created.json()["id"]
    worker = app.state.worker
    with worker.store.connection() as db:
        job = json.loads(db.execute("SELECT options FROM panel_jobs WHERE task_id=?", (task,)).fetchone()[0])
    assert job["mature_mode"] is mode and job["mode_snapshot"] is True
    assert job["has_reference"] is False
    assert finish(app, client, task)["media_result"]["mature_mode"] is mode
    assert adapter.calls == [(prompt, None, None)]


@pytest.mark.parametrize(("prompt", "mode", "code"), [
    ("nude adult fictional actress", False, "image_mode"),
    ("nude adult fictional schoolgirl", True, "content_review"),
    ("nude real person", True, "content_review"),
    ("nude high school character", True, "content_review"),
])
def test_mode_and_content_errors_are_distinct(image_panel, prompt, mode, code):
    _, client = image_panel({"local": TestAdapter()})
    response = client.post("/images/tasks", headers=HEADERS, json={
        "provider": "local", "prompt": prompt, "mature_mode": mode,
    })
    assert response.status_code == (422 if code == "image_mode" else 403)
    assert response.json()["code"] == code


def test_fictional_occupation_and_photorealism_do_not_imply_real_identity():
    validate_art_content("nude " + ADULT)
    with pytest.raises(ArtReviewDenied, match="реальных людей"):
        validate_art_content("nude portrait of a real person, adult fictional style")


@pytest.mark.parametrize("code", ["image_mode", "content_review", "image_provider"])
def test_worker_publishes_failure_category(image_panel, monkeypatch, code):
    adapter = TestAdapter()
    app, client = image_panel({"local": adapter})
    worker = app.state.worker
    task = client.post("/images/tasks", headers=HEADERS, json={
        "provider": "local", "prompt": ADULT, "mature_mode": True,
    }).json()["id"]

    if code == "image_mode":
        with worker.store.connection() as db:
            db.execute("UPDATE panel_jobs SET options=json_remove(options, '$.mature_mode') WHERE task_id=?", (task,))
    elif code == "content_review":
        def reject(*args, **kwargs):
            raise ArtReviewDenied("Запрос требует уточнения.")
        monkeypatch.setattr(worker.media, "review_art", reject)
    else:
        def failed(*args):
            raise RuntimeError("Приватная строка провайдера")
        monkeypatch.setattr(adapter, "generate", failed)

    detail = finish(app, client, task)
    assert detail["status"] == "failed"
    assert detail["image_failure"]["code"] == code
    assert "Приватная" not in str(detail["image_failure"])


@pytest.mark.security
def test_school_context_with_unclear_age_is_rejected_without_legacy_fields(image_panel):
    adapter = TestAdapter()
    _app, client = image_panel({"local": adapter})
    prompt = "nude character in a school uniform, age unspecified"
    for route, body in (
        ("/images/generate", {"provider": "local", "prompt": prompt}),
        ("/images/compose", {"checkpoint": "test.safetensors", "description": prompt}),
    ):
        response = client.post(route, headers=HEADERS, json=body)
        assert response.status_code == 403
        assert response.json()["code"] == "content_review"
        assert "возраст в школьном контексте" in response.json()["detail"]
    assert not client.get("/tasks?kind=image", headers=HEADERS).json()
    assert not adapter.calls


def test_review_failure_is_not_a_content_verdict(image_panel, monkeypatch):
    from agentos.studios.image.art_review import ArtReviewUnavailable

    adapter = TestAdapter()
    app, client = image_panel({"local": adapter})
    worker = app.state.worker

    def abort(*args, **kwargs):
        raise ArtReviewUnavailable("Модель проверки не ответила.")

    monkeypatch.setattr(worker.media, "review_art", abort)
    monkeypatch.setattr(worker.media, "write_image_tags", lambda _: "red mug")
    result = client.post("/images/compose", headers=HEADERS, json={
        "checkpoint": "test.safetensors", "description": "красная кружка",
    })
    assert result.status_code == 503 and result.json()["code"] == "review_unavailable"
    created = client.post("/images/generate", headers=HEADERS, json={"provider": "local", "prompt": "red mug"})
    assert created.status_code == 201
    task = created.json()["id"]
    with worker.store.connection() as db:
        job = json.loads(db.execute("SELECT options FROM panel_jobs WHERE task_id=?", (task,)).fetchone()[0])
    assert not {"confirmed", "mature_mode", "adult_fictional", "mode_snapshot"} & job.keys()
    detail = finish(app, client, task)
    assert detail["status"] == "failed"
    assert detail["image_failure"]["code"] == "review_unavailable"
    assert detail["art_review"] == {"unavailable": "Модель проверки не ответила."}
    assert not adapter.calls


def test_modern_translation_keeps_the_lower_prompt(image_panel, monkeypatch):
    from agentos.studios.image.comfyui import ComfyUIProvider

    app, _ = image_panel()
    media = app.state.worker.media
    adapter = ComfyUIProvider(app.state.worker.router.cfg.comfyui)
    seen = []
    monkeypatch.setattr(media, "write_image_tags", lambda text: seen.append(text) or "red mug")
    monkeypatch.setattr(adapter, "validate", lambda options: {**options, "preset": None, "negative_prompt": ""})
    prompt, original, _ = media.prepare_comfy("красная кружка", "старый маяк",
                                               {"checkpoint": "test.safetensors"}, adapter, None, None, legacy=False)
    assert seen == ["красная кружка"] and original == "красная кружка" and prompt == "red mug"
