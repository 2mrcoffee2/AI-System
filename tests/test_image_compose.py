"""Составление запроса на подставной Ollama через локальный API."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from agentos.config import Config
from agentos.panel import create_app
from agentos.router import ChatResult, OllamaUnavailable

HEADERS = {"Host": "localhost", "Authorization": "Bearer t"}


class FakeRouter:
    cfg = Config.model_validate({"roles": {"small": {"model": "fake"}}})

    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def chat(self, role, messages, **options):
        self.calls.append((role, messages[-1]["content"], options))
        if isinstance(self.answer, Exception):
            raise self.answer
        return ChatResult(role, "fake", self.answer)


def compose(tmp_path, description, answer):
    router = FakeRouter(answer)
    client = TestClient(create_app(router, tmp_path, token="t"))
    response = client.post("/images/compose", headers=HEADERS, json={
        "description": description, "checkpoint": "ponyDiffusionV6XL.safetensors",
    })
    return router.calls, response


def test_compose_preset_and_short_model_lifetime(tmp_path):
    calls, response = compose(tmp_path, "маяк в тумане", "<think>черновик</think> lighthouse, fog")
    assert response.status_code == 200
    data = response.json()
    assert data["prompt"] == "score_9, score_8_up, score_7_up, lighthouse, fog"
    assert "blurry" in data["negative_prompt"]
    assert (data["width"], data["height"], data["steps"]) == (832, 1216, 25)
    assert calls == [("small", "маяк в тумане", {"think": False, "num_predict": 400, "keep_alive": 0})]


@pytest.mark.security
@pytest.mark.parametrize("blocked", ["nude child", "nude celebrity"])
@pytest.mark.parametrize("before", [True, False])
def test_compose_rechecks_restrictions(tmp_path, blocked, before):
    calls, response = compose(tmp_path, blocked if before else "маяк", "lighthouse" if before else blocked)
    assert response.status_code == 403
    assert len(calls) == (0 if before else 1)


def test_compose_reports_local_model_unavailable(tmp_path):
    _, response = compose(tmp_path, "маяк", OllamaUnavailable("offline"))
    assert response.status_code == httpx.codes.SERVICE_UNAVAILABLE
    assert "вручную" in response.json()["detail"]


@pytest.mark.parametrize("checkpoint, pony", [
    ("ponyDiffusionV6XL.safetensors", True),
    ("sdxl.safetensors", False),
])
def test_queue_composes_description_and_saves_clip_graph(tmp_path, monkeypatch, checkpoint, pony):
    from agentos.art_consent import CONSENT_TEXT, ArtConsent
    from agentos.comfyui import CYRILLIC, ComfyOptions, ComfyUIProvider

    description = "портрет рыцаря в доспехах, мягкий свет, масляная живопись"
    tags = "knight portrait, armor, soft lighting, oil painting"
    router = FakeRouter(tags)
    adapter = ComfyUIProvider(router.cfg.comfyui)
    monkeypatch.setattr(adapter, "capabilities", lambda: {
        "online": True, "checkpoints": [checkpoint], "workflows": ["basic-v1", "sdxl-pony-v1"],
        "samplers": ["euler", "euler_ancestral"],
    })
    app = create_app(router, tmp_path, token="t", image_providers={"comfyui": adapter})
    client = TestClient(app)
    worker = app.state.worker
    ArtConsent(worker.store).confirm(None, CONSENT_TEXT)
    body = {"provider": "comfyui", "description": description, "options": {"checkpoint": checkpoint}}
    response = client.post("/images/tasks", headers=HEADERS, json=body)
    assert response.status_code == 201, response.text
    task = worker.store.task(response.json()["id"])
    def job(task_id):
        with worker.store.connection() as db:
            row = db.execute("SELECT options FROM panel_jobs WHERE task_id=?", (task_id,)).fetchone()
        return json.loads(row["options"])

    params = job(task["id"])
    graph = adapter.workflow(task["request"], ComfyOptions.model_validate(params["options"]), "test")
    texts = [node["inputs"]["text"] for node in graph.values() if node["class_type"] == "CLIPTextEncode"]
    assert all(not CYRILLIC.search(text) for text in texts)
    assert router.calls[0][1] == params["description"] == description
    if pony:
        assert graph["2"]["class_type"] == "CLIPSetLastLayer" and graph["2"]["inputs"]["stop_at_clip_layer"] == -2
        assert texts[0] == "score_9, score_8_up, score_7_up, " + tags
        assert {"child", "loli", "shota", "underage", "young"} <= set(texts[1].split(", "))
        override = {**body, "prompt": tags, "options": {"checkpoint": checkpoint, "workflow": "basic-v1"}}
        response = client.post("/images/tasks", headers=HEADERS, json=override)
        assert response.status_code == 201
        assert job(response.json()["id"])["options"]["workflow"] == "basic-v1"
    else:
        assert texts == [tags, ""]
        assert not any(node["class_type"] == "CLIPSetLastLayer" for node in graph.values())

    response = client.post("/images/tasks", headers=HEADERS, json={
        **body, "description": "интимное изображение реальной женщины", "prompt": tags})
    assert response.status_code == 403 and len(router.calls) == 1

    response = client.post("/images/tasks", headers=HEADERS, json={
        **body, "prompt": tags, "options": {"checkpoint": checkpoint, "negative_prompt": "размытость"}})
    assert response.status_code == 201
    assert router.calls[-1][1] == "размытость"
    assert job(response.json()["id"])["options"]["negative_prompt"] == tags

    router.answer = OllamaUnavailable("offline")
    response = client.post("/images/tasks", headers=HEADERS, json=body)
    assert response.status_code == 503 and "на английском вручную" in response.json()["detail"]
    with worker.store.connection() as db:
        assert db.execute("SELECT count(*) FROM tasks").fetchone()[0] == (3 if pony else 2)
