"""Передача 18+ от API до worker отдельно от согласия и проверки."""

import json

import pytest

from agentos.art_review import ArtReviewDenied
from agentos.comfyui import validate_art_request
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
    validate_art_request("nude " + ADULT, True)
    with pytest.raises(ArtReviewDenied, match="реальных людей"):
        validate_art_request("nude portrait of a real person, adult fictional style", True)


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
