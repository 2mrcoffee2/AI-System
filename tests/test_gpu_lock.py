"""T17.3: единая блокировка GPU между Ollama и ComfyUI."""

import json
import threading
import time
from io import BytesIO

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from agentos.core.config import Config
from agentos.core.gpu import GpuBusy, GpuCoordinator
from agentos.panel.panel import create_app

HEADERS = {"Authorization": "Bearer t", "Host": "localhost"}


def png():
    stream = BytesIO()
    Image.new("RGB", (8, 8), "red").save(stream, format="PNG")
    return stream.getvalue()


def ollama_transport(order):
    def handle(request):
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": "qwen2.5-coder:7b"}, {"name": "qwen3-embedding:0.6b"}]})
        body = json.loads(request.content)
        if request.url.path == "/api/generate" and "embedding" in body["model"]:
            return httpx.Response(400, json={"error": "embedding model"})
        order.append(f"ollama:{request.url.path}:{body['model']}:keep_alive={body['keep_alive']}")
        return httpx.Response(200, json={})
    return httpx.MockTransport(handle)


class LocalAdapter:
    name = "Локальный генератор"
    destination = "127.0.0.1"
    external = False
    key_env = None
    accepts_reference = False

    def __init__(self, order, fail=False):
        self.order, self.fail = order, fail

    def available(self):
        return True

    def generate(self, prompt, reference, key):
        self.order.append("generate")
        if self.fail:
            raise RuntimeError("ComfyUI упал")
        return png(), "image/png"

    def free(self):
        self.order.append("comfyui:/free")
        return True


def make_app(tmp_path, adapter, order):
    cfg = Config.model_validate({"roles": {"coder": {"model": "x"}}})
    app = create_app(type("R", (), {"cfg": cfg})(), tmp_path / "data", token="t", image_providers={"local": adapter})
    worker = app.state.worker
    worker.gpu = GpuCoordinator(worker.data_dir, "http://127.0.0.1:11434", transport=ollama_transport(order), poll_s=0.01)
    return app, TestClient(app)


def run_task(app, client, task, timeout=5):
    worker = app.state.worker
    worker.start()
    try:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status = client.get(f"/tasks/{task}", headers=HEADERS).json()
            if status["status"] in {"done", "failed", "error", "interrupted", "cancelled"}:
                return status
            time.sleep(.02)
        pytest.fail("задача не завершилась")
    finally:
        worker.stop()


def test_order_unload_ollama_then_generate_then_free_comfyui(tmp_path):
    order = []
    app, client = make_app(tmp_path, LocalAdapter(order), order)
    task = client.post("/images/tasks", headers=HEADERS, json={"provider": "local", "prompt": "кадр"}).json()["id"]
    assert run_task(app, client, task)["status"] == "done"
    assert order == ["ollama:/api/generate:qwen2.5-coder:7b:keep_alive=0",
                     "ollama:/api/embed:qwen3-embedding:0.6b:keep_alive=0", "generate", "comfyui:/free"]
    events = {event["component"]: json.loads(event["payload"]) for event in app.state.worker.store.events(task)}
    assert events["gpu_prepare"]["ollama_unloaded"] == ["qwen2.5-coder:7b", "qwen3-embedding:0.6b"]
    assert events["gpu_release"] == {"comfyui_freed": True}


def test_comfyui_freed_even_when_generation_fails(tmp_path):
    order = []
    app, client = make_app(tmp_path, LocalAdapter(order, fail=True), order)
    task = client.post("/images/tasks", headers=HEADERS, json={"provider": "local", "prompt": "кадр"}).json()["id"]
    assert run_task(app, client, task)["status"] in {"failed", "error", "interrupted"}
    assert order[-2:] == ["generate", "comfyui:/free"]


def test_generation_waits_for_running_model_task_and_shows_reason(tmp_path):
    order = []
    app, client = make_app(tmp_path, LocalAdapter(order), order)
    gpu = GpuCoordinator(app.state.worker.data_dir, poll_s=0.01)
    holding, release = threading.Event(), threading.Event()

    def code_task():
        with gpu.model_work():
            holding.set()
            release.wait(5)
            order.append("code-task-finished")

    thread = threading.Thread(target=code_task)
    thread.start()
    holding.wait(2)
    task = client.post("/images/tasks", headers=HEADERS, json={"provider": "local", "prompt": "кадр"}).json()["id"]
    worker = app.state.worker
    worker.start()
    try:
        for _ in range(200):
            detail = client.get(f"/tasks/{task}", headers=HEADERS).json()
            if (detail.get("current_action") or {}).get("stage") == "gpu_wait":
                break
            time.sleep(.01)
        assert detail["current_action"]["stage"] == "gpu_wait"
        assert "задача с моделью Ollama" in detail["current_action"]["reason"]
        assert "generate" not in order
        release.set()
        thread.join(2)
        for _ in range(300):
            if client.get(f"/tasks/{task}", headers=HEADERS).json()["status"] == "done":
                break
            time.sleep(.01)
    finally:
        release.set()
        worker.stop()
    assert order.index("code-task-finished") < order.index("generate")


def test_exclusive_and_shared_never_overlap(tmp_path):
    gpu = GpuCoordinator(tmp_path, poll_s=0.005)
    active = {"model": 0, "image": 0}
    violations = []
    lock = threading.Lock()

    def worker(kind):
        context = gpu.image_work() if kind == "image" else gpu.model_work()
        with context:
            with lock:
                active[kind] += 1
                if active["image"] and (active["model"] or active["image"] > 1):
                    violations.append(dict(active))
            time.sleep(0.02)
            with lock:
                active[kind] -= 1

    threads = [threading.Thread(target=worker, args=(kind,)) for kind in ["model", "image"] * 6]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert violations == []


def test_waiting_is_cancellable(tmp_path):
    gpu = GpuCoordinator(tmp_path, poll_s=0.01)
    cancel = threading.Event()
    waits = []
    with gpu.model_work():
        threading.Timer(0.05, cancel.set).start()
        with pytest.raises(GpuBusy), gpu.image_work(on_wait=waits.append, cancel=cancel):
            pytest.fail("генерация не должна начаться")
    assert len(waits) == 1


def test_task_service_holds_shared_lock_for_whole_run(tmp_path, monkeypatch):
    from agentos.agent.engine import TaskService

    seen = []
    gpu = GpuCoordinator(tmp_path, poll_s=0.01)

    def fake_run(self, *args, **kwargs):
        cancel = threading.Event()
        cancel.set()
        try:
            with gpu.image_work(cancel=cancel):
                seen.append("image started during task")
        except GpuBusy:
            seen.append("image blocked")
        return "task"

    monkeypatch.setattr(TaskService, "_run", fake_run)
    cfg = Config.model_validate({"roles": {"coder": {"model": "x"}}})
    assert TaskService(type("R", (), {"cfg": cfg})(), tmp_path).run("x") == "task"
    assert seen == ["image blocked"]
