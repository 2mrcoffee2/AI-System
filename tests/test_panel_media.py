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
    ("POST", "/images/generate"), ("POST", "/media/task/publish"),
    ("GET", "/images/gallery"), ("GET", "/images/trash"),
    ("GET", "/images/trash/task/thumbnail"), ("POST", "/images/trash/task/restore"),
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


def test_image_artifact_can_be_saved_downloaded_and_deleted(panel, tmp_path, monkeypatch):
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
    monkeypatch.setattr(app.state.worker.media.managed, "root", lambda _: root)
    assert client.delete(f"/media/{task}/image.png", headers=HEADERS).status_code == 200
    assert client.get(f"/media/{task}/image.png", headers=HEADERS).status_code == 404
    assert (root / "работа.png").read_bytes() == data


def test_failed_photo_keeps_safe_diagnostic_after_restart(panel, monkeypatch):
    from agentos.router import StructuredOutputError

    app, client = panel()
    monkeypatch.setattr("agentos.panel_media.installed_roles",
                        lambda router: dict.fromkeys(("coder", "heavy", "vision"), True))
    monkeypatch.setattr("agentos.panel_media.scene_image_available", lambda: True)

    def describe(*args, **kwargs):
        raise StructuredOutputError("Приватный ответ модели", detail="пустой content")

    monkeypatch.setattr("agentos.panel_media.describe_photo", describe)
    payload = {
        "prompt": "куб", "backend": "blender", "mime": "image/png",
        "reference": base64.b64encode(bitmap()).decode(),
    }
    task = client.post("/scene/tasks", headers=HEADERS, json=payload).json()["id"]
    following = client.post("/scene/tasks", headers=HEADERS, json=payload).json()["id"]
    assert finish(app, client, following)["status"] == "failed"
    assert client.get(f"/tasks/{task}", headers=HEADERS).json()["status"] == "failed"
    with TestClient(create_app(app.state.worker.router, app.state.worker.data_dir,
                               token="test-panel")) as restarted:
        detail = restarted.get(f"/tasks/{task}", headers=HEADERS)
    result = detail.json()["media_result"]
    assert result["failure"]["stage"] == "describe_photo"
    assert result["failure"]["attempt"] == 1
    assert result["failure"]["next_step"]
    assert "пустой content" in result["failure"]["reason"]
    assert "Приватный ответ модели" not in detail.text


def test_archived_scene_recovers_child_review_without_leaking_text(panel):
    from agentos.state import Store

    app, client = panel()
    worker = app.state.worker
    task = worker.enqueue("куб", "", None, "scene", {"backend": "blender"}, None)
    worker.store.transition(task, "running")
    worker.media.event(task, "stage", {"stage": "model", "attempt": 1})
    worker.media.event(task, "media_result", {
        "backend": "blender", "status": "agent_failed", "attempts": 1, "files": [],
        "feedback": "verify_failed",
    })
    worker.store.transition(task, "failed")
    store = Store(worker.data_dir / "runs" / task / "scene-state" / "state.sqlite")
    child = store.create("Приватный запрос", "")
    with store.connection() as db:
        store._event(db, child, "final_review", {
            "critic_passed": False,
            "issues": [{"description": "ModuleNotFoundError: No module named 'bpy'. Приватный текст"}],
        })
    detail = client.get(f"/tasks/{task}", headers=HEADERS)
    failure = detail.json()["media_result"]["failure"]
    assert failure["child_id"] == child
    assert failure["stage"] == "model" and failure["attempt"] == 1
    assert "bpy" in failure["reason"]
    assert "Приватн" not in detail.text


@pytest.mark.parametrize("has_stage", [False, True])
def test_old_scene_without_media_result(panel, has_stage):
    app, client = panel()
    worker = app.state.worker
    task = worker.enqueue("куб", "", None, "scene", {"backend": "blender"}, None)
    worker.store.transition(task, "running")
    if has_stage:
        worker.media.event(task, "stage", {"stage": "describe_photo", "attempt": None})
        worker.media.event(task, "error", {"type": "StructuredOutputError"})
    worker.store.transition(task, "failed")
    result = client.get(f"/tasks/{task}", headers=HEADERS).json()["media_result"]
    assert result["backend"] == "blender" and result["status"] == "failed" and result["files"] == []
    failure = result["failure"]
    assert failure["attempt"] == (1 if has_stage else None)
    assert failure["stage"] == ("describe_photo" if has_stage else None)
    assert failure["reason"] == ("Модель vision не вернула корректный JSON." if has_stage
                                 else "Подробности сбоя не сохранились.")


def test_scene_vision_keeps_schema_and_budget_for_thinking_model(tmp_path):
    import json

    import httpx

    from agentos.photo_scene import describe_photo
    from agentos.router import Router
    from agentos.scene_pipeline import SceneRequirements, review_image

    photo = tmp_path / "photo.png"
    from PIL import ImageDraw

    frame = Image.new("RGB", (24, 24), "black")
    ImageDraw.Draw(frame).rectangle((6, 6, 18, 18), fill="navy")
    frame.save(photo)
    response_by_field = {
        "description": {"description": "Куб"},
        "passed": {"passed": True},
    }

    def respond(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3-vl:4b"}]})
        payload = json.loads(request.content)
        assert payload["model"] == "qwen3-vl:4b"
        assert base64.b64decode(payload["messages"][0]["images"][0]) == photo.read_bytes()
        field = payload["format"]["required"][0]
        assert payload["think"] is (field == "passed")
        if payload["options"]["num_predict"] <= 1536:
            return httpx.Response(200, json={"done_reason": "length", "message": {"content": ""}})
        return httpx.Response(200, json={"message": {"content": json.dumps(response_by_field[field])}})

    cfg = Config.model_validate({"roles": {"vision": {"model": "qwen3-vl:4b"}}})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        router = Router(cfg, client)
        assert describe_photo(photo.name, tmp_path, router).description == "Куб"
        assert review_image(photo, SceneRequirements(description="Куб"), router).passed


@pytest.mark.parametrize(("content", "reason", "thinking", "expected"), [
    ("", "stop", "Анализ изображения", None),
    ("", "stop", "", "пустой content"),
    ('{"description":', "length", "", "ответ оборван по лимиту"),
    ('{"description":', "stop", "", "синтаксически неверный JSON"),
    ('{"description": "  "}', "stop", "", "JSON не соответствует схеме"),
    ('{"features": ["Куб"]}', "stop", "", "JSON не соответствует схеме"),
], ids=["thinking-only", "empty", "length", "syntax", "blank-description", "missing-description"])
def test_describe_photo_handles_invalid_content(tmp_path, content, reason, thinking, expected):
    import json

    import httpx

    from agentos.photo_scene import describe_photo
    from agentos.router import Router, StructuredOutputError

    photo = tmp_path / "photo.png"
    photo.write_bytes(bitmap())
    calls = []

    def respond(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3-vl:4b"}]})
        payload = json.loads(request.content)
        calls.append(payload)
        if thinking and payload["think"]:
            return httpx.Response(200, json={"message": {"content": '{"description": "Куб"}'}})
        return httpx.Response(200, json={"done_reason": reason,
                                        "message": {"content": content, "thinking": thinking}})

    cfg = Config.model_validate({"roles": {"vision": {"model": "qwen3-vl:4b"}}})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        router = Router(cfg, client)
        if expected is None:
            assert describe_photo(photo.name, tmp_path, router).description == "Куб"
            assert [call["think"] for call in calls] == [False, True]
            assert calls[1] == {**calls[0], "think": True}
        else:
            with pytest.raises(StructuredOutputError, match=expected):
                describe_photo(photo.name, tmp_path, router)
            assert len(calls) == 1


def test_openscad_photo_records_relations_and_separate_size_axes(tmp_path):
    import json

    import httpx

    from agentos.photo_scene import describe_photo
    from agentos.router import Router
    from agentos.scene_pipeline import PHOTO_LAYOUT_TOKEN_BUDGET

    photo = tmp_path / "photo.png"
    photo.write_bytes(bitmap())
    response = {"description": "Два тела", "features": ["призма", "овал"],
                "position": "призма левее и ближе", "proportions": "овал выше и уже",
                "support": "общая плоскость", "dimensions_mm": None}

    def respond(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3-vl:4b"}]})
        payload = json.loads(request.content)
        assert payload["options"]["num_predict"] == PHOTO_LAYOUT_TOKEN_BUDGET
        assert {"position", "proportions", "support"} <= set(payload["format"]["required"])
        assert base64.b64decode(payload["messages"][0]["images"][0]) == photo.read_bytes()
        return httpx.Response(200, json={"message": {"content": json.dumps(response)}})

    cfg = Config.model_validate({"roles": {"vision": {"model": "qwen3-vl:4b"}}})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = describe_photo(photo.name, tmp_path, Router(cfg, client), layout=True)
    assert result.features == ["призма", "овал"]
    assert "призма левее и ближе" in result.description
    assert "овал выше и уже" in result.description
    assert "общая плоскость" in result.description
    assert result.dimensions_mm is None


@pytest.mark.parametrize(("signature", "reason"), [
    ("AttributeError: 'Mesh' object has no attribute 'use_auto_smooth'", "Mesh.use_auto_smooth"),
    ('AttributeError: Calling operator "bpy.ops.export_mesh.stl" error', "устаревший оператор экспорта STL"),
    ("NameError: name 'finish' is not defined", "инструмент finish внутри Python-кода"),
])
def test_archived_scene_reports_known_blender_error_without_raw_log(panel, signature, reason):
    from agentos.scene_diagnostics import scene_failure
    from agentos.state import Store

    app, client = panel()
    worker = app.state.worker
    task = worker.enqueue("Кронштейн", "", None, "scene", {"backend": "blender"}, None)
    worker.store.transition(task, "running")
    store = Store(worker.data_dir / "runs" / task / "scene-state" / "state.sqlite")
    child = store.create("Приватное описание", "")
    diagnostic = scene_failure("model", 1, "verify_failed", child_id=child)
    worker.media.event(task, "media_result", {
        "backend": "blender", "status": "agent_failed", "attempts": 1, "files": [],
        "failure": diagnostic, "feedback": diagnostic["reason"],
    })
    worker.store.transition(task, "failed")

    log = signature + ". Приватный вывод"
    action = store.begin_action(child, {"stage": "verify"})
    store.finish_action(action, {"exit_code": 0, "stderr": log})
    response = client.get(f"/tasks/{task}", headers=HEADERS)
    assert response.json()["media_result"]["failure"] == diagnostic

    action = store.begin_action(child, {"stage": "verify"})
    store.finish_action(action, {"exit_code": 1, "stderr": log})
    response = client.get(f"/tasks/{task}", headers=HEADERS)
    failure = response.json()["media_result"]["failure"]
    assert failure["stage"] == "model" and failure["attempt"] == 1
    assert failure["step"] == "blender_verify"
    assert reason in failure["reason"]
    assert failure["next_step"]
    assert "Приватн" not in response.text
