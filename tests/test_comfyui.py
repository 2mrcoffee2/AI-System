"""Контракт ComfyUI проверяется на изолированном HTTP-сервере без генератора."""

import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from PIL import Image

from agentos.comfyui import ComfyUIProvider, ImageCancelled, validate_art_request
from agentos.config import ComfyUICfg, Config
from agentos.panel import create_app
from agentos.router import ChatResult

pytestmark = pytest.mark.security


@contextmanager
def server():
    state = SimpleNamespace(calls=[], body=None, identifier=str(uuid4()), finish=True,
                            bad_path=False, offline=False, targeted=True)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def respond(self, value, status=200):
            data = json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            state.calls.append(("GET", self.path))
            if state.offline:
                self.respond({}, 503)
            elif self.path == "/system_stats":
                self.respond({"system": {"comfyui_version": "test"}})
            elif self.path == "/object_info/CheckpointLoaderSimple":
                self.respond({"CheckpointLoaderSimple": {"input": {"required": {"ckpt_name": [["test.safetensors"]]}}}})
            elif self.path == "/object_info/KSampler":
                self.respond({"KSampler": {"input": {"required": {"sampler_name": [["euler"]]}}}})
            elif self.path.startswith("/history/"):
                name = "../private.png" if state.bad_path else state.body["prompt"]["7"]["inputs"]["filename_prefix"] + "_00001_.png"
                self.respond({state.identifier: {"status": {"completed": True}, "outputs": {
                    "7": {"images": [{"filename": name, "subfolder": "", "type": "output"}]}}}} if state.finish else {})
            elif self.path.startswith("/view?"):
                image = BytesIO()
                Image.new("RGB", (16, 16)).save(image, format="PNG")
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.end_headers()
                self.wfile.write(image.getvalue())
            else:
                self.respond({}, 404)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            state.calls.append(("POST", self.path, body))
            if self.path == "/prompt":
                state.body = body
                self.respond({"prompt_id": state.identifier})
            elif self.path.endswith("/cancel"):
                self.respond({"cancelled": True}, 200 if state.targeted else 404)
            elif self.path == "/queue":
                self.send_response(200)
                self.end_headers()
            else:
                self.respond({}, 404)

    backend = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=backend.serve_forever, daemon=True)
    thread.start()
    try:
        adapter = ComfyUIProvider(ComfyUICfg(endpoint=f"http://127.0.0.1:{backend.server_port}"), poll_s=.01)
        yield adapter, state
    finally:
        backend.shutdown()
        backend.server_close()
        thread.join(timeout=2)


def test_local_workflow_status_and_real_http_artifact():
    with server() as (adapter, state):
        assert adapter.capabilities()["checkpoints"] == ["test.safetensors"]
        emitted = []
        data, mime = adapter.generate_job("Вымышленный взрослый рыцарь", None, {
            "checkpoint": "test.safetensors", "negative_prompt": "blur", "width": 640,
            "height": 512, "steps": 8, "sampler": "euler", "seed": 7,
        }, threading.Event(), threading.Event(), lambda *args: emitted.append(args))
        assert mime == "image/png" and data.startswith(b"\x89PNG")
        assert state.body["prompt"]["5"]["inputs"]["seed"] == 7
        assert state.body["prompt"]["3"]["inputs"]["text"] == "blur"
        assert state.body["prompt"]["4"]["inputs"]["width"] == 640
        assert emitted == [("comfy_submission", {"prompt_id": state.identifier})]
        assert len([call for call in state.calls if call[:2] == ("POST", "/prompt")]) == 1


@pytest.mark.parametrize("targeted", [True, False])
def test_cancel_is_bound_to_own_prompt_and_never_global(targeted):
    with server() as (adapter, state):
        state.finish, state.targeted = False, targeted
        cancel = threading.Event()
        def emitted(component, _payload):
            if component == "comfy_submission":
                cancel.set()
        with pytest.raises(ImageCancelled):
            adapter.generate_job("Взрослый персонаж", None, {"checkpoint": "test.safetensors"},
                                 cancel, threading.Event(), emitted)
        posts = [call for call in state.calls if call[0] == "POST"]
        assert any(call[1] == f"/api/jobs/{state.identifier}/cancel" for call in posts)
        assert not any(call[1] == "/interrupt" for call in posts)
        if not targeted:
            assert posts[-1] == ("POST", "/queue", {"delete": [state.identifier]})


def test_missing_checkpoint_offline_unknown_nodes_and_output_path():
    with server() as (adapter, state):
        with pytest.raises(ValueError, match="checkpoint"):
            adapter.validate({"checkpoint": "missing"})
        with pytest.raises(ValueError):
            adapter.validate({"checkpoint": "test.safetensors", "workflow": {"evil": "node"}})
        state.bad_path = True
        with pytest.raises(ValueError, match="путь"):
            adapter.generate_job("куб", None, {"checkpoint": "test.safetensors"},
                                 threading.Event(), threading.Event(), lambda *_args: None)
        assert not any(call[1].startswith("/view") for call in state.calls)
        state.offline = True
        assert adapter.capabilities()["online"] is False


def test_unknown_submission_is_not_retried():
    calls = []
    def broken(request):
        calls.append(request.url.path)
        if request.url.path == "/prompt":
            raise httpx.ReadTimeout("synthetic-private-url")
        if request.url.path.endswith("CheckpointLoaderSimple"):
            return httpx.Response(200, json={"CheckpointLoaderSimple": {"input": {"required": {"ckpt_name": [["test"]]}}}})
        if request.url.path.endswith("KSampler"):
            return httpx.Response(200, json={"KSampler": {"input": {"required": {"sampler_name": [["euler"]]}}}})
        return httpx.Response(200, json={})
    provider = ComfyUIProvider(ComfyUICfg(), transport=httpx.MockTransport(broken))
    with pytest.raises(httpx.ReadTimeout):
        provider.generate_job("арт", None, {"checkpoint": "test"},
                              threading.Event(), threading.Event(), lambda *_: None)
    assert calls.count("/prompt") == 1


def test_generation_timeout_cancels_own_job():
    with server() as (adapter, state):
        state.finish = False
        adapter.timeout_s = .02
        events = []
        with pytest.raises(TimeoutError):
            adapter.generate_job("арт", None, {"checkpoint": "test.safetensors"},
                                 threading.Event(), threading.Event(), lambda *args: events.append(args))
        assert any(call[1] == f"/api/jobs/{state.identifier}/cancel" for call in state.calls)
        assert events[-1][0] == "comfy_cancel"


def test_backend_failure_after_submission_does_not_resubmit():
    with server() as (adapter, state):
        def emitted(component, _payload):
            if component == "comfy_submission":
                state.offline = True
        with pytest.raises(RuntimeError, match="HTTP 503"):
            adapter.generate_job("арт", None, {"checkpoint": "test.safetensors"},
                                 threading.Event(), threading.Event(), emitted)
        assert len([call for call in state.calls if call[:2] == ("POST", "/prompt")]) == 1


@pytest.mark.parametrize("endpoint", ["https://127.0.0.1:8188", "http://localhost:8188",
                                     "http://192.168.1.2:8188", "http://127.0.0.1:8188/path",
                                     "http://key@127.0.0.1:8188"])
def test_endpoint_rejects_external_and_credentials(endpoint):
    with pytest.raises(ValueError):
        ComfyUIProvider(ComfyUICfg(endpoint=endpoint))


def test_art_policy_requires_explicit_adult_fictional_scenario():
    with pytest.raises(PermissionError):
        validate_art_request("adult fictional knight", False)
    with pytest.raises(PermissionError):
        validate_art_request("nude underage child", True)
    validate_art_request("adult fictional knight in a game", True)
    validate_art_request("nude adult fictional knight in Sussex, childless", True)
    validate_art_request("erotic adult fictional characters", True)


def isolated_router(cfg, tags=None):
    """Заменить помощник Ollama в проверках изолированного HTTP-сервера."""
    cfg.roles["small"] = cfg.roles["coder"]
    tags = tags or {"вымышленный взрослый рыцарь": "adult fictional knight", "арт": "art"}

    class ScriptedRouter:
        def chat(self, role, messages, **options):
            return ChatResult(role, "fake", tags[messages[-1]["content"]])

    router = ScriptedRouter()
    router.cfg = cfg
    return router


def test_comfy_panel_to_gallery_and_project(tmp_path):
    import time

    from fastapi.testclient import TestClient

    with server() as (provider, state):
        cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}},
                                     "comfyui": {"enabled": True, "endpoint": provider.endpoint}})
        app = create_app(isolated_router(cfg), tmp_path / "data",
                         token="test")
        root = tmp_path / "project"
        root.mkdir()
        with app.state.worker.store.connection() as db:
            db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)", (
                "project", "project", r"D:\test", str(root), "mirror", "confidential", "now"))
        headers = {"Host": "localhost", "Authorization": "Bearer test"}
        with TestClient(app) as client:
            providers = client.get("/images/providers", headers=headers).json()["providers"]
            assert providers[0]["available"] is True
            assert providers[0]["capabilities"]["checkpoints"] == ["test.safetensors"]
            data = {"prompt": "вымышленный взрослый рыцарь", "provider": "comfyui", "project_id": "project",
                    "adult_fictional": True, "options": {"checkpoint": "test.safetensors", "seed": 77}}
            # S17: флажок в запросе больше не заменяет подтверждение проекта.
            assert client.post("/images/tasks", headers=headers, json=data).status_code == 403
            consent = client.get("/art-consent", headers=headers, params={"project_id": "project"}).json()
            assert client.post("/art-consent", headers=headers,
                               json={"project_id": "project", "text": consent["text"]}).status_code == 200
            response = client.post("/images/tasks", headers=headers, json=data)
            assert response.status_code == 201
            task = response.json()["id"]
            for _ in range(200):
                detail = client.get(f"/tasks/{task}", headers=headers).json()
                if detail["status"] in {"done", "failed"}:
                    break
                time.sleep(.01)
            assert detail["status"] == "done"
            assert detail["current_action"] is None
            assert detail["media_result"]["parameters"]["seed"] == 77
            assert client.get(f"/media/{task}/image.png", headers=headers).content.startswith(b"\x89PNG")
            assert client.post(f"/media/{task}/save", headers=headers, json={"filename": "result.png"}).status_code == 200
            assert (root / "result.png").is_file()
            journal = client.get(f"/tasks/{task}/journal", headers=headers).json()
            assert any(item["component"] == "comfy_submission" for item in journal)
            assert len([call for call in state.calls if call[:2] == ("POST", "/prompt")]) == 1


def test_comfy_running_cancel_settles_queue_without_reexecution(tmp_path):
    import time

    from fastapi.testclient import TestClient

    with server() as (provider, state):
        state.finish = False
        cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}}})
        app = create_app(isolated_router(cfg), tmp_path,
                         token="test", image_providers={"comfyui": provider})
        headers = {"Host": "localhost", "Authorization": "Bearer test"}
        from agentos.art_consent import CONSENT_TEXT, ArtConsent

        ArtConsent(app.state.worker.store).confirm(None, CONSENT_TEXT)
        with TestClient(app) as client:
            task = client.post("/images/tasks", headers=headers, json={
                "prompt": "арт", "provider": "comfyui", "adult_fictional": True,
                "options": {"checkpoint": "test.safetensors"}}).json()["id"]
            for _ in range(200):
                if state.body is not None:
                    break
                time.sleep(.01)
            assert state.body is not None
            assert client.post(f"/tasks/{task}/cancel", headers=headers).status_code == 200
            for _ in range(200):
                detail = client.get(f"/tasks/{task}", headers=headers).json()
                if detail["status"] == "cancelled":
                    break
                time.sleep(.01)
            assert detail["status"] == "cancelled"
            assert any(call[1] == f"/api/jobs/{state.identifier}/cancel" for call in state.calls)
            with app.state.worker.store.connection() as db:
                assert db.execute("SELECT status FROM actions WHERE task_id=?", (task,)).fetchone()[0] == "unknown"
            assert len([call for call in state.calls if call[:2] == ("POST", "/prompt")]) == 1
