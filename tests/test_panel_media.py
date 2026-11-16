"""HTTP-контракты медиа, включая очередь и защиту экспорта."""

import base64
import time
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from agentos.config import Config
from agentos.panel import create_app
from agentos.scene_pipeline import SceneResult

HEADERS = {"Authorization": "Bearer test-panel", "Host": "localhost"}


def bitmap(fmt="PNG"):
    stream = BytesIO()
    Image.new("RGB", (12, 10), "navy").save(stream, format=fmt)
    return stream.getvalue()


class TestAdapter:
    __test__ = False
    name = "Тест"
    destination = "Тестовая среда"
    external = False
    key_env = "AGENTOS_TEST_IMAGE_KEY"
    accepts_reference = True

    def __init__(self):
        self.calls = []

    def available(self):
        return True

    def generate(self, prompt, reference, key):
        self.calls.append((prompt, reference, key))
        return bitmap(), "image/png"


@pytest.fixture
def panel(tmp_path):
    def make(adapters=None):
        cfg = Config.model_validate({"roles": {"coder": {"model": "test"}}})
        router = type("Router", (), {"cfg": cfg})()
        app = create_app(router, tmp_path / "data", token="test-panel", image_providers=adapters)
        return app, TestClient(app)
    return make


def project(app, tmp_path, *, privacy="confidential"):
    root = tmp_path / "work"
    root.mkdir()
    with app.state.worker.store.connection() as db:
        db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)",
                   ("project", "project", r"D:\test", str(root), "mirror", privacy, "now"))
    return root


def finish(app, client, task):
    worker = app.state.worker
    worker.start()
    try:
        for _ in range(200):
            status = client.get(f"/tasks/{task}", headers=HEADERS).json()
            if status["status"] in {"done", "failed", "interrupted", "error"}:
                return status
            time.sleep(.01)
        pytest.fail("Задача не завершилась")
    finally:
        worker.stop()


@pytest.mark.parametrize(("method", "path"), [
    ("GET", "/scene/capabilities"), ("POST", "/scene/tasks"),
    ("GET", "/images/providers"), ("POST", "/images/tasks"),
    ("GET", "/media/task/image.png"), ("DELETE", "/media/task/image.png"),
    ("POST", "/media/task/save"), ("GET", "/status/roles"), ("GET", "/tasks/task/journal"),
])
def test_media_routes_require_token_and_same_origin(panel, method, path):
    _, client = panel()
    assert client.request(method, path, headers={"Host": "localhost"}).status_code == 401
    assert client.request(method, path, headers={**HEADERS, "Origin": "http://evil.invalid"}).status_code == 403
    assert client.request(method, path, headers={**HEADERS, "Host": "evil.invalid"}).status_code == 400


def test_missing_provider_enqueues_nothing(panel):
    app, client = panel()
    assert client.get("/images/providers", headers=HEADERS).json() == {"providers": []}
    response = client.post("/images/tasks", headers=HEADERS, json={"provider": "missing", "prompt": "дом"})
    assert response.status_code == 503
    assert client.get("/tasks?kind=image", headers=HEADERS).json() == []
    assert app.state.worker.store.claim_next(panel_only=True) is None


@pytest.mark.parametrize("changed", ["privacy", "destination"])
def test_external_image_requires_opt_in_and_open_project(panel, tmp_path, monkeypatch, changed):
    adapter = TestAdapter()
    adapter.external = True
    app, client = panel({"external": adapter})
    project(app, tmp_path)
    data = {"provider": "external", "prompt": "изображение", "project_id": "project", "confirmed": True}
    post = lambda values: client.post("/images/tasks", headers=HEADERS, json=values)
    assert post(data).status_code == 403
    with app.state.worker.store.connection() as db:
        db.execute("UPDATE projects SET privacy='open' WHERE id='project'")
    assert post(data).status_code == 503
    app.state.worker.router.cfg.cloud.enabled = True
    monkeypatch.setenv(adapter.key_env, "synthetic-credential")
    assert post({**data, "confirmed": False}).status_code == 403
    assert post({**data, "prompt": "token=synthetic-secret"}).status_code == 403
    assert post({**data, "project_id": "absent"}).status_code == 404
    response = client.get("/images/providers", headers=HEADERS)
    assert response.json()["providers"][0]["available"]
    assert "synthetic-credential" not in response.text
    assert adapter.calls == []
    assert post(data).status_code == 201
    if changed == "privacy":
        with app.state.worker.store.connection() as db:
            db.execute("UPDATE projects SET privacy='confidential' WHERE id='project'")
    else:
        adapter.destination = "Новый адрес"
    queued = client.get("/tasks?kind=image", headers=HEADERS).json()[0]["id"]
    assert finish(app, client, queued)["status"] == "failed"
    assert adapter.calls == []


@pytest.mark.parametrize(("data", "mime", "status"), [
    (b"<svg onload='alert(1)'/>", "image/svg+xml", 422),
    (b"truncated", "image/png", 422),
    (bitmap(), "image/jpeg", 422),
    (b"x" * 2_000_001, "image/png", 413),
    (b"x" * 3_000_000, "image/png", 413),
])
def test_invalid_image_upload_is_rejected(panel, data, mime, status):
    _, client = panel()
    response = client.post("/scene/tasks", headers=HEADERS, json={
        "prompt": "куб", "reference": base64.b64encode(data).decode(), "mime": mime,
    })
    assert response.status_code == status


def test_scene_preflight_and_export(panel, monkeypatch):
    app, client = panel()
    monkeypatch.setattr("agentos.panel_media.installed_roles",
                        lambda router: {"coder": True, "heavy": True, "vision": False})
    monkeypatch.setattr("agentos.panel_media.scene_image_available", lambda: False)
    assert client.post("/scene/tasks", headers=HEADERS, json={"prompt": "куб"}).status_code == 503
    monkeypatch.setattr("agentos.panel_media.scene_image_available", lambda: True)
    photo = {"reference": base64.b64encode(bitmap("JPEG")).decode(), "mime": "image/jpeg"}
    assert client.post("/scene/tasks", headers=HEADERS, json={"prompt": "куб", **photo}).status_code == 503

    def build(requirements, router, data_dir, workspace, **options):
        assert requirements.dimensions_mm == (1, 2, 3)
        assert requirements.features == ["отверстие"]
        assert options["backend"] == "blender"
        assert not router.cfg.cloud.enabled
        workspace.mkdir()
        (workspace / "file.stl").write_bytes(b"solid test")
        (workspace / "file.png").write_bytes(bitmap())
        return SceneResult("geometry_only", 1, workspace, "file.stl", "file.png", "")

    monkeypatch.setattr("agentos.panel_media.build_scene", build)
    response = client.post("/scene/tasks", headers=HEADERS, json={
        "prompt": "куб", "backend": "blender", "dimensions_mm": [1, 2, 3], "features": ["отверстие"],
    })
    assert response.status_code == 201
    task = response.json()["id"]
    assert client.get("/tasks", headers=HEADERS).json() == []
    result = finish(app, client, task)["media_result"]
    assert result["status"] == "geometry_only"
    assert result["visual_review"] is False
    png = client.get(f"/media/{task}/preview.png", headers=HEADERS)
    assert png.status_code == 200 and png.headers["content-type"] == "image/png"
    assert png.headers["x-content-type-options"] == "nosniff"
    stl = client.get(f"/media/{task}/model.stl", headers=HEADERS)
    assert stl.headers["content-type"] == "application/octet-stream"
    assert stl.content == b"solid test"
    assert client.get(f"/media/{task}/reference.png", headers=HEADERS).status_code == 404


def test_image_artifact_can_be_saved_downloaded_and_deleted(panel, tmp_path):
    adapter = TestAdapter()
    app, client = panel({"local": adapter})
    root = project(app, tmp_path)
    task = client.post("/images/tasks", headers=HEADERS, json={
        "prompt": "рисунок", "provider": "local", "project_id": "project",
        "reference": base64.b64encode(bitmap("JPEG")).decode(), "mime": "image/jpeg",
    }).json()["id"]
    assert finish(app, client, task)["status"] == "done"
    assert adapter.calls[0][1].startswith(b"\x89PNG")
    data = client.get(f"/media/{task}/image.png", headers=HEADERS).content
    assert data.startswith(b"\x89PNG")
    assert client.post(f"/media/{task}/save", headers=HEADERS, json={"filename": "../escape.png"}).status_code == 422
    assert client.post(f"/media/{task}/save", headers=HEADERS, json={"filename": "работа.png"}).status_code == 200
    assert (root / "работа.png").read_bytes() == data
    assert client.post(f"/media/{task}/save", headers=HEADERS, json={"filename": "работа.png"}).status_code == 409
    assert client.get(f"/media/{task}/%2e%2e%2fstate.sqlite", headers=HEADERS).status_code == 404
    assert client.delete(f"/media/{task}/image.png", headers=HEADERS).status_code == 200
    assert client.get(f"/media/{task}/image.png", headers=HEADERS).status_code == 404
    assert (root / "работа.png").read_bytes() == data
