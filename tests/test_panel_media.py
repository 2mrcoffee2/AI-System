"""HTTP-контракты медиа, включая очередь и защиту экспорта."""

import base64
import time
from hashlib import sha256
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from agentos.core.config import Config
from agentos.core.state import Store
from agentos.panel.panel import create_app
from agentos.studios.scene.scene_pipeline import SceneResult
from agentos.studios.scene.scene_templates import OrganizerParameters, organizer_source
from agentos.studios.scene.scene_tools import openscad_command
from agentos.tools import Snapshots, Workspace
from agentos.tools.base import ToolError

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


def test_sprint_resume_claims_interrupted_checkpoint_once(panel):
    app, client = panel()
    worker = app.state.worker
    task = worker.store.create("Analytics", "Independent test")
    worker.store.transition(task, "running")
    checkpoint = {"phase": "verifying", "checkpoint": "/isolated/sprint/p1-R02-1"}
    worker.media.event(task, "coding_sprint", checkpoint)
    assert client.post(f"/tasks/{task}/sprint-resume", headers=HEADERS, json={}).status_code == 409
    worker.store.transition(task, "interrupted")
    assert client.post(f"/tasks/{task}/sprint-resume", headers=HEADERS,
                       json={"evidence": "The existing verification stopped."}).status_code == 200
    assert client.post(f"/tasks/{task}/sprint-resume", headers=HEADERS, json={}).status_code == 409
    assert worker.store.task(task)["status"] == "queued"
    assert worker.media.latest(task, "coding_sprint") == {
        **checkpoint, "resume_evidence": "The existing verification stopped.",
    }


@pytest.mark.parametrize(("method", "path"), [
    ("GET", "/scene/capabilities"), ("POST", "/scene/tasks"),
    ("GET", "/scene/templates"), ("POST", "/scene/template-tasks"), ("POST", "/scene/tasks/task/rebuild"),
    ("GET", "/images/providers"), ("POST", "/images/tasks"),
    ("POST", "/images/generate"), ("POST", "/media/task/publish"),
    ("GET", "/images/gallery"), ("GET", "/images/trash"),
    ("GET", "/images/trash/task/thumbnail"), ("POST", "/images/trash/task/restore"),
    ("GET", "/media/task/image.png"), ("DELETE", "/media/task/image.png"),
    ("GET", "/media/task/model.scad"),
    ("POST", "/media/task/save"), ("GET", "/status/roles"), ("GET", "/tasks/task/journal"),
])
def test_media_routes_require_token_and_same_origin(panel, method, path):
    _, client = panel()
    assert client.request(method, path, headers={"Host": "localhost"}).status_code == 401
    assert client.request(method, path, headers={**HEADERS, "Origin": "http://evil.invalid"}).status_code == 403
    assert client.request(method, path, headers={**HEADERS, "Host": "evil.invalid"}).status_code == 400


def test_scene_template_versions_and_validation(panel, monkeypatch):
    app, client = panel()
    calls = []

    def render(template, directory, sandbox, stage):
        parameters = OrganizerParameters.model_validate(template["parameters"])
        calls.append(parameters.width_mm)
        stage("openscad_verify", 1)
        if parameters.width_mm == 160:
            raise ToolError("Сбой OpenSCAD")
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "model.stl").write_bytes(b"stl")
        (directory / "preview.png").write_bytes(bitmap())
        return SceneResult("geometry_only", 1, directory, "model.stl", "preview.png", "",
                           {"extents": [parameters.width_mm, parameters.depth_mm, parameters.height_mm]},
                           source=organizer_source(parameters))

    def model(*args):
        pytest.fail("Шаблон не должен обращаться к Ollama")

    monkeypatch.setattr("agentos.panel.routes_scene.local_ollama", model)
    monkeypatch.setattr("agentos.panel.routes_scene.render_organizer", render)
    catalog = client.get("/scene/templates", headers=HEADERS).json()
    assert catalog[0]["schema"]["properties"]["width_mm"]["default"] == 120
    start = {"project_id": None, "template_id": "organizer", "template_version": 1, "parameters": {}}
    monkeypatch.setattr("agentos.panel.routes_scene.scene_image_available", lambda: False)
    assert client.post("/scene/template-tasks", headers=HEADERS, json=start).status_code == 503
    monkeypatch.setattr("agentos.panel.routes_scene.scene_image_available", lambda: True)
    assert client.post("/scene/template-tasks", headers=HEADERS, json={**start, "template_version": 2}).status_code == 404
    assert client.post("/scene/template-tasks", headers=HEADERS, json={**start, "source": "cube(3);"}).status_code == 422
    for changes in ({"width_mm": "150"}, {"width_mm": True}, {"unknown": 42},
                    {"width_mm": 40, "wall_mm": 8, "compartments": 8}):
        response = client.post("/scene/template-tasks", headers=HEADERS, json={**start, "parameters": changes})
        assert response.status_code == 422
    response = client.post("/scene/template-tasks", headers=HEADERS, json=start)
    assert response.status_code == 201
    first = response.json()["id"]
    assert client.get(f"/tasks/{first}", headers=HEADERS).json()["scene_status"]["template"]["version"] == 1
    first_result = finish(app, client, first)["media_result"]
    assert first_result["template"]["parent_task_id"] is None
    assert first_result["geometry"]["extents"] == [120, 70, 30]
    original_url = first_result["source"]["download_url"]
    original = client.get(original_url, headers=HEADERS).content
    assert b"width_mm = 120;" in original

    def rebuild(width, project_id=None):
        return client.post(f"/scene/tasks/{first}/rebuild", headers=HEADERS,
                           json={"project_id": project_id, "parameters": {"width_mm": width}})

    assert rebuild(150, "unrelated").status_code == 404
    response = rebuild(150)
    assert response.status_code == 201
    second = response.json()["id"]
    assert first != second
    result = finish(app, client, second)["media_result"]
    assert result["template"]["parent_task_id"] == first
    assert result["geometry"]["extents"] == [150, 70, 30]
    source = client.get(result["source"]["download_url"], headers=HEADERS)
    assert b"width_mm = 150;" in source.content
    assert finish(app, client, rebuild(160).json()["id"])["status"] == "failed"
    assert client.get(original_url, headers=HEADERS).content == original
    for artifact in ("model.stl", "preview.png"):
        assert client.get(f"/media/{first}/{artifact}", headers=HEADERS).status_code == 200
    assert calls == [120, 150, 160]


def test_missing_provider_enqueues_nothing(panel):
    app, client = panel()
    assert client.get("/images/providers", headers=HEADERS).json() == {"providers": []}
    response = client.post("/images/tasks", headers=HEADERS, json={"provider": "missing", "prompt": "дом"})
    assert response.status_code == 503
    assert client.get("/tasks?kind=image", headers=HEADERS).json() == []
    assert app.state.worker.store.claim_next(panel_only=True) is None


def test_character_is_project_scoped_and_text_does_not_require_vision(panel, tmp_path, monkeypatch):
    app, client = panel()
    project(app, tmp_path)
    worker = app.state.worker
    monkeypatch.setattr(worker.media.managed, "root", lambda _: tmp_path / "work")
    monkeypatch.setattr("agentos.panel.routes_scene.installed_roles", lambda _: {"fast": True})
    monkeypatch.setattr("agentos.panel.routes_scene.scene_image_available", lambda: True)
    monkeypatch.setattr("agentos.panel.routes_scene.docker_image_available", lambda _: True)
    body = {"backend": "auto", "prompt": "Masked human character", "project_id": "project"}
    denied = client.post("/scene/tasks", headers=HEADERS,
                         json={**body, "reference": base64.b64encode(bitmap()).decode(), "mime": "image/png"})
    assert denied.status_code == 503 and "vision" in denied.json()["detail"]
    accepted = client.post("/scene/tasks", headers=HEADERS, json=body)
    assert accepted.status_code == 201
    tid = accepted.json()["id"]
    route = client.get(f"/tasks/{tid}", headers=HEADERS).json()["scene_status"]["route"]
    assert route == {"engine": "blender", "mode": "character", "requested": "auto", "automatic": True}

    def build(task, job, reference, artifacts, stage, cancel):
        assert not reference and job["asset"] == "character"
        (artifacts.root / "model.glb").write_bytes(b"glTF")
        (artifacts.root / "model.blend").write_bytes(b"BLENDER")
        return {"status": "done", "backend": "blender", "files": ["model.glb", "model.blend"],
                "asset": {"triangles": 42}, "route": job["route"]}

    monkeypatch.setattr(worker.media, "scene", build)
    source = finish(app, client, tid)["media_result"]["source"]
    assert source["name"] == "model.blend"
    assert client.get(source["download_url"], headers=HEADERS).content == b"BLENDER"
    url = f"/media/{tid}/model.glb"
    assert client.get(url + "?project_id=another", headers=HEADERS).status_code == 404
    response = client.get(url + "?project_id=project", headers=HEADERS)
    assert response.content == b"glTF"
    assert response.headers["content-type"] == "model/gltf-binary"
    archive = f"/scene/tasks/{tid}/archive"
    assert client.post(archive + "?project_id=another", headers=HEADERS).status_code == 404
    assert client.post(archive + "?project_id=project", headers=HEADERS).json() == {"archived": True}
    assert client.get(url + "?project_id=project", headers=HEADERS).status_code == 404
    archived = client.get("/tasks?kind=scene&project_id=project&archived=true", headers=HEADERS).json()
    assert [item["id"] for item in archived] == [tid]
    assert client.post(archive + "?project_id=project&archived=false", headers=HEADERS).json() == {"archived": False}
    assert client.get(url + "?project_id=project", headers=HEADERS).content == b"glTF"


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
    monkeypatch.setattr("agentos.panel.routes_scene.installed_roles",
                        lambda router: {"coder": True, "heavy": True, "vision": False})
    monkeypatch.setattr("agentos.panel.routes_scene.scene_image_available", lambda: False)
    assert client.post("/scene/tasks", headers=HEADERS, json={"prompt": "куб"}).status_code == 503
    monkeypatch.setattr("agentos.panel.routes_scene.scene_image_available", lambda: True)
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

    monkeypatch.setattr("agentos.panel.routes_scene.build_scene", build)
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
    assert result["source"] == {"status": "unavailable", "reason": "not_openscad"}
    assert client.get(f"/media/{task}/model.scad", headers=HEADERS).status_code == 404
    assert client.post(f"/scene/tasks/{task}/rebuild", headers=HEADERS,
                       json={"project_id": None, "parameters": {}}).status_code == 409


def test_openscad_source_is_published_with_scene_and_scoped_to_project(panel, tmp_path, monkeypatch):
    app, client = panel()
    project(app, tmp_path)
    worker = app.state.worker
    target = tmp_path / "work"
    with worker.store.connection() as db:
        db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)",
                   ("other", "other", r"D:\other", str(tmp_path / "other"), "mirror", "confidential", "now"))
    monkeypatch.setattr(worker.media.managed, "root", lambda _: target)
    monkeypatch.setattr("agentos.panel.routes_scene.installed_roles", lambda _: {"coder": True})
    monkeypatch.setattr("agentos.panel.routes_scene.scene_image_available", lambda: True)
    source = b"// byte fidelity\r\ncube(7);\r\n"

    def build(requirements, router, data_dir, workspace, **options):
        workspace.mkdir()
        (workspace / "file.stl").write_bytes(b"solid test")
        (workspace / "file.png").write_bytes(bitmap())
        return SceneResult("done", 2, workspace, "file.stl", "file.png", "", source=source)

    monkeypatch.setattr("agentos.panel.routes_scene.build_scene", build)
    task = client.post("/scene/tasks", headers=HEADERS, json={
        "prompt": "куб", "backend": "openscad", "project_id": "project",
    }).json()["id"]
    result = finish(app, client, task)["media_result"]
    url = f"/media/{task}/model.scad"
    digest = sha256(source).hexdigest()
    assert result["files"] == ["model.stl", "preview.png", "scene-report.json", "model.scad"]
    assert result["source"] == {"status": "available", "name": "model.scad",
                                "download_url": url + "?project_id=project", "sha256": digest}
    response = client.get(result["source"]["download_url"], headers=HEADERS)
    assert response.status_code == 200
    assert response.content == source
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"] == 'attachment; filename="model.scad"'
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"
    assert client.get(url, headers=HEADERS).status_code == 404
    assert client.get(url, headers=HEADERS, params={"project_id": "other"}).status_code == 404
    assert not list((target / "3d").glob("*.part"))
    assert client.get(f"/media/{task}/%2e%2e%2fmodel.scad", headers=HEADERS).status_code == 404
    assert client.get(f"/media/{task}/model.py", headers=HEADERS).status_code == 404
    assert client.get(f"/media/{task}/model.stl", headers=HEADERS).status_code == 404
    assert client.get(f"/media/{task}/model.stl", params={"project_id": "other"}, headers=HEADERS).status_code == 404
    assert client.get(f"/media/{task}/model.stl", params={"project_id": "project"}, headers=HEADERS).content == b"solid test"
    preview = client.get(f"/media/{task}/preview.png", params={"project_id": "project"}, headers=HEADERS)
    assert preview.status_code == 200
    assert client.post(f"/scene/tasks/{task}/rebuild", headers=HEADERS,
                       json={"project_id": "project", "parameters": {}}).status_code == 409
    with Image.open(BytesIO(preview.content)) as image:
        assert image.size == (12, 10) and image.getpixel((0, 0))[:3] == (0, 0, 128)
    registered = worker.media.managed.entry(task, "model.scad")
    copy = target / registered["folder"] / registered["filename"]
    assert copy.read_bytes() == source
    canonical = worker.media.workspace(task).root / "model.scad"
    canonical.unlink()
    assert client.get(result["source"]["download_url"], headers=HEADERS).content == source
    copy.write_bytes(b"changed")
    canonical.symlink_to(copy)
    assert client.get(result["source"]["download_url"], headers=HEADERS).status_code == 404
    assert client.get(f"/tasks/{task}", headers=HEADERS).json()["media_result"]["source"]["status"] == "unavailable"


@pytest.mark.parametrize("evidence", ["missing", "unverified", "verified", "modified", "symlink", "other_attempt"])
def test_legacy_openscad_source_requires_matching_verified_snapshot(panel, evidence):
    app, client = panel()
    worker = app.state.worker
    with worker.store.connection() as db:
        task = worker.store.insert_task(db, "куб", "", None, "scene")
        db.execute("UPDATE tasks SET status='done' WHERE id=?", (task,))
    media = worker.media
    media.event(task, "media_result", {"status": "done", "backend": "openscad",
                                      "attempts": 1, "files": ["model.stl", "preview.png"]})
    run = worker.data_dir / "runs" / task
    source = b"cube(2);\r\n"
    if evidence == "unverified":
        (Workspace(run / "scene-work").root / "model.scad").write_bytes(source)
    elif evidence != "missing":
        child_store = Store(run / "scene-state" / "state.sqlite")
        child = child_store.create("куб")
        with child_store.connection() as db:
            db.execute("UPDATE tasks SET status='done' WHERE id=?", (child,))
        mesh = "_renders/model.stl"
        command = f"rm -f {mesh} && {openscad_command('model.scad', mesh)} && test -s {mesh}"
        action = child_store.begin_action(child, {"stage": "verify", "command": command})
        child_store.finish_action(action, {"exit_code": 0, "timed_out": False})
        check_attempt = 2 if evidence == "other_attempt" else 1
        media.event(task, "scene_script", {"status": "ok", "attempt": check_attempt, "child_id": child})
        work = Workspace(run / "scene-work")
        path = work.root / "model.scad"
        path.write_bytes(source)
        Snapshots(work, run / "scene-state" / "runs" / child / "snapshots.git").snapshot("компиляция")
        if evidence == "modified":
            path.write_bytes(b"cube(3);")
        elif evidence == "symlink":
            target = run / "different.scad"
            target.write_bytes(source)
            path.unlink()
            path.symlink_to(target)
    result = client.get(f"/tasks/{task}", headers=HEADERS).json()["media_result"]
    response = client.get(f"/media/{task}/model.scad", headers=HEADERS)
    if evidence == "verified":
        assert result["source"]["status"] == "available"
        assert response.content == source
    else:
        assert result["source"] == {"status": "unavailable", "reason": "source_not_verified"}
        assert response.status_code == 404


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
    from agentos.core.router import StructuredOutputError

    app, client = panel()
    monkeypatch.setattr("agentos.panel.routes_scene.installed_roles",
                        lambda router: dict.fromkeys(("coder", "heavy", "vision"), True))
    monkeypatch.setattr("agentos.panel.routes_scene.scene_image_available", lambda: True)

    def describe(*args, **kwargs):
        raise StructuredOutputError("Приватный ответ модели")

    monkeypatch.setattr("agentos.panel.routes_scene.describe_photo", describe)
    task = client.post("/scene/tasks", headers=HEADERS, json={
        "prompt": "куб", "backend": "blender", "mime": "image/png",
        "reference": base64.b64encode(bitmap()).decode(),
    }).json()["id"]
    assert finish(app, client, task)["status"] == "failed"
    with TestClient(create_app(app.state.worker.router, app.state.worker.data_dir,
                               token="test-panel")) as restarted:
        detail = restarted.get(f"/tasks/{task}", headers=HEADERS)
    result = detail.json()["media_result"]
    assert result["failure"]["stage"] == "describe_photo"
    assert result["failure"]["attempt"] == 1
    assert result["failure"]["next_step"]
    assert "Приватный ответ модели" not in detail.text


def test_archived_scene_recovers_child_review_without_leaking_text(panel):
    from agentos.core.state import Store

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

    from agentos.core.router import Router
    from agentos.studios.scene.photo_scene import describe_photo
    from agentos.studios.scene.scene_pipeline import SceneRequirements, review_image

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
        assert payload["think"] is False
        assert base64.b64decode(payload["messages"][0]["images"][0]) == photo.read_bytes()
        field = payload["format"]["required"][0]
        if payload["options"]["num_predict"] <= 1536:
            return httpx.Response(200, json={"done_reason": "length", "message": {"content": ""}})
        return httpx.Response(200, json={"message": {"content": json.dumps(response_by_field[field])}})

    cfg = Config.model_validate({"roles": {"vision": {"model": "qwen3-vl:4b"}}})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        router = Router(cfg, client)
        assert describe_photo(photo.name, tmp_path, router).description == "Куб"
        assert review_image(photo, SceneRequirements(description="Куб"), router).passed


def test_openscad_photo_records_relations_and_separate_size_axes(tmp_path):
    import json

    import httpx

    from agentos.core.router import Router
    from agentos.studios.scene.photo_scene import describe_photo
    from agentos.studios.scene.scene_pipeline import PHOTO_LAYOUT_TOKEN_BUDGET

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


def test_archived_scene_reports_known_blender_api_error_without_raw_log(panel):
    from agentos.core.state import Store
    from agentos.studios.scene.scene_diagnostics import scene_failure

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

    log = "AttributeError: 'Mesh' object has no attribute 'use_auto_smooth'. Приватный вывод"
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
    assert "Mesh.use_auto_smooth" in failure["reason"]
    assert "Blender" in failure["next_step"]
    assert "Приватн" not in response.text


def test_character_edit_keeps_ancestors_and_sheet(panel, monkeypatch, tmp_path):
    import json

    from agentos.studios.scene.character_sheet import CharacterSheet
    from agentos.studios.scene.model_versions import details

    app, client = panel()
    project(app, tmp_path)
    worker = app.state.worker
    monkeypatch.setattr("agentos.panel.routes_scene.installed_roles", lambda *_: {})
    monkeypatch.setattr("agentos.panel.routes_scene.scene_image_available", lambda: True)
    monkeypatch.setattr("agentos.panel.routes_scene.docker_image_available", lambda *_: True)
    monkeypatch.setattr("agentos.panel.routes_scene.cc0_available", lambda *_: False)
    options = {"windows_path": r"D:\test", "asset": "character"}
    parent = worker.enqueue("Друид", "", "project", "scene", options)
    first = parent
    sheet = CharacterSheet(seed=713, cloak={"id": "cloak_long"}).model_dump()
    for number, request in enumerate(("сделай плащ короче", "добавь шлем"), 2):
        worker.store.transition(parent, "running")
        worker.store.transition(parent, "done")
        with worker.media.workspace(parent).open_file("scene-report.json", "w") as stream:
            json.dump({"provider": "blender-kit", "spec": sheet}, stream)
        response = client.post("/scene/tasks", headers=HEADERS, json={
            "project_id": "project", "prompt": request, "asset": "character", "backend": "blender",
            "body_base": "own", "revision_of": parent, "edit_character": True})
        assert response.status_code == 201, response.text
        child = response.json()["id"]
        with worker.store.connection() as db:
            version = details(db, child)
            assert (version["version"], version["parent_task"]) == (number, parent)
            assert version["model_id"] == details(db, first)["model_id"]
            options = db.execute("SELECT options FROM panel_jobs WHERE task_id=?", (child,)).fetchone()[0]
            sheet = json.loads(options)["edited_spec"]
        assert sheet["seed"] == 713 and sheet["cloak"]["id"] == "cloak_short"
        parent = child
    assert sheet["headwear"]["id"] == "helmet"
    assert json.loads(worker.media.read_artifact(first, "scene-report.json", 65536))["spec"]["cloak"]["id"] == "cloak_long"
