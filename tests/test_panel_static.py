"""Статика панели 2.0, сводный статус сервисов и лента шагов."""

import re
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from agentos import cli
from agentos.core.config import Config
from agentos.panel import panel_system
from agentos.panel.panel import create_app

ROOT = Path(__file__).parents[1] / "agentos" / "panel"
STATIC = ROOT / "static"
HEADERS = {"Authorization": "Bearer test-token", "Host": "localhost"}


class FakeRouter:
    cfg = Config.model_validate({"roles": {"coder": {"model": "fake-coder"},
                                           "vision": {"model": "qwen3-vl:4b"}}})


@pytest.fixture
def client(tmp_path):
    app = create_app(FakeRouter(), tmp_path / "data", token="test-token")
    return TestClient(app), app


def own_sources():
    """Собственные файлы панели без сторонней библиотеки в vendor/."""
    return [ROOT / "panel.html", *sorted(STATIC.glob("*.js")), *sorted(STATIC.glob("*.css"))]


@pytest.mark.security
def test_static_has_no_external_urls():
    allowed = re.compile(r"https?://(?:127\.0\.0\.1|localhost)(?::\d+)?(?:/|$)")
    offenders = []
    for path in own_sources():
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"https?://[^\s'\"`)<>]+", text):
            if match.group(0) == "http://www.w3.org/2000/svg" or allowed.match(match.group(0)):
                continue
            offenders.append(f"{path.name}: {match.group(0)}")
        assert "@import" not in text and "//cdn" not in text, path.name
    assert offenders == []


@pytest.mark.security
def test_static_never_inserts_html_from_data():
    forbidden = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function")
    for path in own_sources():
        text = path.read_text(encoding="utf-8")
        assert not [word for word in forbidden if word in text], path.name
    core = (STATIC / "panel.js").read_text(encoding="utf-8")
    assert "sessionStorage.setItem('agentos-token'" in core
    assert not [path.name for path in own_sources() if "localStorage" in path.read_text(encoding="utf-8")]
    assert "<script>" not in (ROOT / "panel.html").read_text(encoding="utf-8")


def test_static_has_no_native_browser_dialogs():
    calls = re.compile(r"\b(?:confirm|alert|prompt)\s*\(")
    offenders = [path.relative_to(STATIC).as_posix() for path in STATIC.rglob("*.js")
                 if calls.search(path.read_text(encoding="utf-8"))]
    assert offenders == []


def test_image_consent_has_no_obsolete_action_label():
    assert all("Подтвердить для проекта" not in path.read_text(encoding="utf-8") for path in own_sources())


def test_vendor_three_is_local_with_license():
    assert (STATIC / "vendor" / "three.module.min.js").stat().st_size > 100_000
    assert "MIT" in (STATIC / "vendor" / "three.license.txt").read_text(encoding="utf-8")
    scene = (STATIC / "scene.js").read_text(encoding="utf-8")
    assert "import('./vendor/three.module.min.js')" in scene


def viewer_source() -> str:
    """Исходник функции createViewer без остального модуля сцены."""
    scene = (STATIC / "scene.js").read_text(encoding="utf-8")
    start = scene.index("function createViewer(")
    return scene[start:scene.index("\nfunction ", start + 1)]


def test_viewer_orbits_camera_and_keeps_model_transform():
    """Перетаскивание двигает камеру вокруг цели; сетка и STL лежат в одной сцене."""
    viewer = viewer_source()
    # Сетка и модель — дети одной сцены, снимаются одной камерой.
    assert "scene.add(group)" in viewer and "scene.add(grid)" in viewer
    assert viewer.count("new T.PerspectiveCamera") == 1
    # Собственный поворот модели задаётся один раз и больше не меняется.
    assert viewer.count("group.rotation.x = -Math.PI / 2") == 1
    for handler in ("pointermove", "wheel", "keydown"):
        block = viewer[viewer.index("'" + handler + "'"):]
        block = block[:block.index("});")]
        assert "group.rotation" not in block, handler
    # Орбита, автовращение и клавиши меняют только ракурс камеры.
    assert "orbit.yaw" in viewer and "orbit.pitch" in viewer and "camera.lookAt(target)" in viewer
    assert "PITCH_LIMIT" in viewer
    assert "sign: event.pointerType === 'mouse' ? -1 : 1" in viewer
    assert "drag.sign * (event.clientX - drag.x)" in viewer
    assert "drag.sign * (drag.y - event.clientY)" in viewer


def test_viewer_publishes_camera_and_model_state():
    """Состояние для проверок: ракурс камеры и собственный поворот модели."""
    viewer = viewer_source()
    assert "canvas.dataset.camera" in viewer and "canvas.dataset.model" in viewer


def test_panel_frame_matches_prototype_metrics():
    """Ключевые размеры каркаса совпадают с согласованным макетом."""
    css = (STATIC / "panel-v3.css").read_text(encoding="utf-8")
    assert "--v3-top:38px" in css and "--v3-bottom:24px" in css
    assert "width:214px" in css and "--v3-inspector:296px" in css and "--v3-history:238px" in css
    assert "min-height:43px; padding:9px 14px" in css
    assert 'body[data-workspace="code"] .feed { padding:16px 18px; }' in css


@pytest.mark.security
def test_static_route_serves_whitelisted_files_only(client):
    test_client, _ = client
    page = test_client.get("/", headers={"Host": "localhost"})
    assert page.status_code == 200
    policy = page.headers["content-security-policy"]
    assert "default-src 'self'" in policy and "script-src 'self'" in policy and "unsafe" not in policy
    script = test_client.get("/static/panel.js", headers={"Host": "localhost"})
    assert script.status_code == 200 and script.headers["content-type"].startswith("text/javascript")
    assert test_client.get("/static/vendor/three.module.min.js", headers={"Host": "localhost"}).status_code == 200
    for name in ("../panel.py", "..%2Fpanel.py", "vendor/../../panel.py", "panel.py", ".hidden.js",
                 "PANEL.js", "missing.js"):
        assert test_client.get("/static/" + name, headers={"Host": "localhost"}).status_code == 404, name
    assert test_client.get("/static/panel.js", headers={"Host": "evil.example"}).status_code == 400
    assert test_client.get("/static/panel.js", headers={"Host": "localhost", "Origin": "http://evil.example"}).status_code == 403
    assert test_client.get("/panel-media.js", headers={"Host": "localhost"}).status_code == 404


def test_page_references_every_module():
    markup = (ROOT / "panel.html").read_text(encoding="utf-8")
    core = (STATIC / "panel.js").read_text(encoding="utf-8")
    assert 'src="/static/panel.js"' in markup and 'href="/static/panel.css"' in markup
    for module in ("code", "scene", "image", "system"):
        assert f"from './{module}.js'" in core


def fake_services(monkeypatch, *, ollama=True, docker="ok", images=(), roles=None):
    def docker_response(args, timeout):
        if docker == "missing":
            raise FileNotFoundError
        return "\n".join(images) if args[0] == "image" else "29.0"

    def models(router, *, timeout):
        if not ollama:
            raise httpx.ConnectError("offline")
        return {role: bool((roles or {}).get(role)) for role in router.cfg.roles}

    monkeypatch.setattr(panel_system, "docker_command", docker_response)
    monkeypatch.setattr(panel_system, "installed_roles", models)


def settled_status(client, headers):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        response = client.get("/system/status", headers=headers)
        assert response.status_code == 200
        body = response.json()
        if all(not item["pending"] for item in body["services"]):
            return body
        time.sleep(0.01)
    pytest.fail("Проверки статуса не завершились")


def test_system_status_reports_problems_with_commands(client, monkeypatch):
    test_client, _ = client
    fake_services(monkeypatch, roles={"coder": True, "vision": False})
    assert test_client.get("/system/status", headers={"Host": "localhost"}).status_code == 401
    services = {item["id"]: item for item in settled_status(test_client, HEADERS)["services"]}
    assert services["ollama"]["state"] == "ok"
    assert services["docker"]["state"] == "ok"
    assert services["image_3d"]["state"] == "failed"
    assert services["image_3d"]["reason"] == "no_image"
    assert "agentos sandbox build --all" in services["image_3d"]["command"]
    assert services["sandbox"]["state"] == "failed"
    assert services["vision"]["command"] == "ollama pull qwen3-vl:4b"
    assert services["comfyui"]["state"] == "unknown" and services["comfyui"]["detail"] == "выключен"
    assert all(item["checked_at"] and item["latency_ms"] >= 0 for item in services.values())


def test_system_status_all_ready_and_no_paths(client, monkeypatch, tmp_path):
    test_client, _ = client
    images = ("agentos-sandbox:py", "agentos-sandbox:node", "agentos-sandbox:build-tools", "agentos-sandbox:3d",
              "agentos-sandbox:dotnet")
    fake_services(monkeypatch, images=images, roles={"coder": True, "vision": True})
    body = settled_status(test_client, HEADERS)
    states = {item["id"]: item["state"] for item in body["services"]}
    assert states == {"ollama": "ok", "docker": "ok", "sandbox": "ok", "image_3d": "ok",
                      "comfyui": "unknown", "unity_refs": "unknown", "vision": "ok", "telegram": "unknown"}
    text = str(body)
    assert str(tmp_path) not in text and "/home/" not in text and "token" not in text.casefold()


def test_system_status_when_services_down(client, monkeypatch):
    test_client, _ = client
    fake_services(monkeypatch, ollama=False, docker="missing")
    services = {item["id"]: item for item in settled_status(test_client, HEADERS)["services"]}
    assert services["ollama"]["state"] == "unknown" and services["ollama"]["reason"] == "offline"
    assert not services["ollama"].get("command")
    assert services["docker"]["detail"] == "не установлен"
    assert services["vision"]["state"] == "unknown"
    assert services["image_3d"]["reason"] == "offline"


def test_hint_commands_exist_in_cli():
    for argv in (["sandbox", "build", "--all", "--help"], ["panel", "--help"]):
        with pytest.raises(SystemExit) as stop:
            cli.main(argv)
        assert stop.value.code == 0
    assert panel_system.BUILD_COMMAND.endswith("agentos sandbox build --all")


def test_task_steps_summarize_actions(client):
    test_client, app = client
    store = app.state.worker.store
    task = store.create("задача")
    store.transition(task, "running")
    plan = store.begin_action(task, {"stage": "plan", "role": "coder"})
    store.finish_action(plan, {"plan": "1. сделать"})
    model = store.begin_action(task, {"stage": "model", "step": 0, "role": "coder"})
    store.finish_action(model, {"message": {"role": "assistant", "tool_calls": [{"function": {"name": "write_file"}}]}})
    tool = store.begin_action(task, {"stage": "tool", "step": 0, "tool": "run_command",
                                     "arguments": '{"cmd": "pytest -q"}'})
    store.finish_action(tool, {"ok": False, "output": "1 failed\nподробности"})
    store.begin_action(task, {"stage": "tool", "step": 1, "tool": "write_file", "arguments": {"path": "app.py"}})
    steps = test_client.get(f"/tasks/{task}/steps", headers=HEADERS).json()
    assert [step["title"] for step in steps] == ["План", "Ход модели · шаг 1", "Команда в песочнице", "Запись файла"]
    assert steps[1]["meta"].endswith("→ write_file")
    assert steps[2]["outcome"] == "failed" and "pytest -q" in steps[2]["meta"] and "1 failed" in steps[2]["meta"]
    assert steps[3]["outcome"] == "running" and "app.py" in steps[3]["meta"]
    assert all(step["started"] for step in steps)
    assert test_client.get("/tasks/missing/steps", headers=HEADERS).status_code == 404


def test_worker_reports_queue_counts(client):
    test_client, app = client
    store = app.state.worker.store
    store.create("первая")
    running = store.create("вторая")
    store.transition(running, "running")
    body = test_client.get("/worker", headers=HEADERS).json()
    assert body["counts"] == {"queued": 1, "running": 1}
    assert "alive" in body


def done_media_task(app, project_id, kind, name, data):
    store = app.state.worker.store
    with store.connection() as db:
        task = store.insert_task(db, "объект", "", project_id, kind)
    store.transition(task, "running")
    store.transition(task, "done")
    with app.state.worker.media.workspace(task).open_file(name, "wb") as stream:
        stream.write(data)
    app.state.worker.media.event(task, "media_result", {"status": "done", "files": [name]})
    return task


def test_scene_model_and_large_image_save_to_mirror_project(client, tmp_path):
    test_client, app = client
    root = tmp_path / "копия"
    root.mkdir()
    with app.state.worker.store.connection() as db:
        db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)",
                   ("project", "project", "D:\\test", str(root), "mirror", "confidential", "now"))
    model = done_media_task(app, "project", "scene", "model.stl", b"solid x\nendsolid x\n")
    response = test_client.post(f"/media/{model}/save", headers=HEADERS,
                                json={"filename": "part.stl", "artifact": "model.stl"})
    assert response.status_code == 200
    assert (root / "part.stl").read_bytes().startswith(b"solid")
    assert test_client.post(f"/media/{model}/save", headers=HEADERS,
                            json={"filename": "part.png", "artifact": "model.stl"}).status_code == 422
    assert test_client.post(f"/media/{model}/save", headers=HEADERS,
                            json={"filename": "../x.stl", "artifact": "model.stl"}).status_code == 422
    big = done_media_task(app, "project", "image", "image.png", b"\x89PNG" + b"0" * 3_000_000)
    assert test_client.post(f"/media/{big}/save", headers=HEADERS,
                            json={"filename": "big.png"}).status_code == 200
    assert (root / "big.png").stat().st_size > 3_000_000
