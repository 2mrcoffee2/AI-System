"""Выбор движка персонажей через API панели."""

import json

from tests.test_panel_media import HEADERS, project
from tests.test_panel_media import panel as scene_panel  # noqa: F401 — фикстура pytest


def test_scene_endpoint_defaults_to_kit_without_ollama(request, tmp_path, monkeypatch):
    app, client = request.getfixturevalue("scene_panel")()
    project(app, tmp_path)
    worker = app.state.worker
    monkeypatch.setattr(worker.media.managed, "root", lambda _: tmp_path / "work")
    monkeypatch.setattr("agentos.panel.routes_scene.installed_roles", lambda _: {})
    monkeypatch.setattr("agentos.panel.routes_scene.scene_image_available", lambda: False)
    monkeypatch.setattr("agentos.panel.routes_scene.docker_image_available", lambda _: True)
    body = {"backend": "blender", "asset": "character", "prompt": "Druid in leafy cloak", "project_id": "project"}
    response = client.post("/scene/tasks", headers=HEADERS, json=body)
    assert response.status_code == 201
    with worker.store.connection() as db:
        options = db.execute("SELECT options FROM panel_jobs WHERE task_id=?", (response.json()["id"],)).fetchone()[0]
    assert json.loads(options)["character_engine"] == "kit"
    monkeypatch.setattr("agentos.panel.routes_scene.scene_image_available", lambda: True)
    monkeypatch.setattr("agentos.panel.routes_scene.installed_roles", lambda _: {"fast": True})
    legacy = client.post("/scene/tasks", headers=HEADERS, json=body | {"character_engine": "legacy"})
    assert legacy.status_code == 201
    with worker.store.connection() as db:
        options = db.execute("SELECT options FROM panel_jobs WHERE task_id=?", (legacy.json()["id"],)).fetchone()[0]
    assert json.loads(options)["character_engine"] == "legacy"


def test_body_choice_is_checked_before_enqueue(request, tmp_path, monkeypatch):
    app, client = request.getfixturevalue("scene_panel")()
    project(app, tmp_path)
    worker = app.state.worker
    monkeypatch.setattr(worker.media.managed, "root", lambda _: tmp_path / "work")
    monkeypatch.setattr("agentos.panel.routes_scene.installed_roles", lambda _: {})
    monkeypatch.setattr("agentos.panel.routes_scene.docker_image_available", lambda _: True)
    monkeypatch.setattr("agentos.panel.routes_scene.scene_image_available", lambda: True)
    monkeypatch.delenv("AGENTOS_CC0_BODY_DIR", raising=False)
    body = {"backend": "blender", "asset": "character", "prompt": "Druid", "project_id": "project"}
    response = client.post("/scene/tasks", headers=HEADERS, json=body | {"body_base": "makehuman"})
    assert response.status_code == 503 and "MakeHuman" in response.json()["detail"]
    monkeypatch.setattr("agentos.panel.routes_scene.cc0_available", lambda _: True)
    for origin in ("own", "makehuman"):
        response = client.post("/scene/tasks", headers=HEADERS, json=body | {"body_base": origin})
        assert response.status_code == 201
        assert worker.media.scene_status(response.json()["id"])["body_base"] == origin
