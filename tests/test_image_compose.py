"""Составление запроса на подставной Ollama через локальный API."""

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
