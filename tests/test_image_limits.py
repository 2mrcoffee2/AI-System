"""T17.2: отдельный лимит для готового PNG (16 МБ) и прежний лимит 2 МБ для референсов."""

import base64
import os
import time
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from agentos.core.bitmaps import MAX_UPLOAD, decode_bitmap
from agentos.core.config import Config
from agentos.panel.panel import create_app

HEADERS = {"Authorization": "Bearer t", "Host": "localhost"}


@pytest.fixture(scope="module")
def big_png():
    """PNG из шума около 6 МБ: шум почти не сжимается."""
    image = Image.frombytes("RGB", (1450, 1450), os.urandom(1450 * 1450 * 3))
    stream = BytesIO()
    image.save(stream, format="PNG")
    data = stream.getvalue()
    assert 5_500_000 < len(data) < 7_500_000
    return data


class BigAdapter:
    name = "Большой кадр"
    destination = "Тест"
    external = False
    key_env = None
    accepts_reference = True

    def __init__(self, data):
        self.data = data

    def available(self):
        return True

    def generate(self, prompt, reference, key):
        return self.data, "image/png"


def test_decoder_limits(big_png):
    with pytest.raises(ValueError, match="лимит"):
        decode_bitmap(big_png, "image/png")
    assert len(decode_bitmap(big_png, "image/png", max_bytes=16_000_000)) > MAX_UPLOAD


@pytest.mark.slow
def test_six_megabyte_png_accepted_as_result_rejected_as_reference(tmp_path, big_png):
    cfg = Config.model_validate({"roles": {"coder": {"model": "x"}}})
    assert cfg.comfyui.max_result_mb == 16
    app = create_app(type("R", (), {"cfg": cfg})(), tmp_path / "data", token="t",
                     image_providers={"big": BigAdapter(big_png)})
    client = TestClient(app)
    reference = client.post("/images/tasks", headers=HEADERS, json={
        "provider": "big", "prompt": "x", "reference": base64.b64encode(big_png).decode(), "mime": "image/png"})
    assert reference.status_code == 413
    task = client.post("/images/tasks", headers=HEADERS, json={"provider": "big", "prompt": "x"}).json()["id"]
    worker = app.state.worker
    worker.start()
    try:
        for _ in range(500):
            status = client.get(f"/tasks/{task}", headers=HEADERS).json()
            if status["status"] in {"done", "failed", "error", "interrupted"}:
                break
            time.sleep(.02)
    finally:
        worker.stop()
    assert status["status"] == "done", status
    assert status["media_result"]["dimensions"] == [1450, 1450]
    downloaded = client.get(f"/media/{task}/image.png", headers=HEADERS)
    assert downloaded.status_code == 200 and len(downloaded.content) > MAX_UPLOAD


def test_result_limit_comes_from_config(tmp_path, big_png):
    cfg = Config.model_validate({"roles": {"coder": {"model": "x"}}, "comfyui": {"max_result_mb": 2}})
    app = create_app(type("R", (), {"cfg": cfg})(), tmp_path / "data", token="t",
                     image_providers={"big": BigAdapter(big_png)})
    assert app.state.worker.media.result_limit == 2_000_000
