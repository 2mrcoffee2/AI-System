"""T17.4: серии кадров, повторяемость seed, прогресс по шагам и отмена серии."""

import base64
import hashlib
import json
import socket
import struct
import threading
import time
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from agentos.comfy_ws import GUID, ProgressListener
from agentos.comfyui import ComfyOptions, ComfyUIProvider
from agentos.config import Config
from agentos.panel import create_app

HEADERS = {"Authorization": "Bearer t", "Host": "localhost"}


def frame_png(seed: int) -> bytes:
    """Подставной backend: цвет кадра однозначно задаётся seed."""
    stream = BytesIO()
    Image.new("RGB", (8, 8), (seed % 256, seed // 256 % 256, 7)).save(stream, format="PNG")
    return stream.getvalue()


class SeededBackend:
    name = "Подставной ComfyUI"
    destination = "127.0.0.1"
    external = False
    key_env = None
    accepts_reference = False

    def __init__(self, gate=None):
        self.seeds, self.gate = [], gate

    def available(self):
        return True

    def validate(self, options):
        return ComfyOptions.model_validate({"checkpoint": "test.safetensors", **options}).model_dump()

    def generate_job(self, prompt, reference, options, cancel, stopped, emit):
        if self.gate is not None:
            self.gate.wait(5)
        for step in (1, 2):
            emit("comfy_progress", {"value": step, "max": 2})
        self.seeds.append(options["seed"])
        return frame_png(options["seed"]), "image/png"

    def free(self):
        return True


def make(tmp_path, backend):
    cfg = Config.model_validate({"roles": {"coder": {"model": "x"}}})
    app = create_app(type("R", (), {"cfg": cfg})(), tmp_path / "data", token="t", image_providers={"comfyui": backend})
    from agentos.art_consent import CONSENT_TEXT, ArtConsent

    ArtConsent(app.state.worker.store).confirm(None, CONSENT_TEXT)
    return app, TestClient(app)


def post_series(client, count, seed=None):
    options = {"seed": seed} if seed is not None else {}
    response = client.post("/images/tasks", headers=HEADERS, json={
        "provider": "comfyui", "prompt": "рыцарь", "options": options, "series": count, "adult_fictional": True})
    assert response.status_code == 201, response.text
    return response.json()


def wait_done(app, client, ids):
    worker = app.state.worker
    worker.start()
    try:
        for _ in range(500):
            states = [client.get(f"/tasks/{task}", headers=HEADERS).json()["status"] for task in ids]
            if all(state in {"done", "failed", "cancelled", "error"} for state in states):
                return states
            time.sleep(.02)
        pytest.fail(f"серия не завершилась: {states}")
    finally:
        worker.stop()


def test_series_of_four_keeps_consecutive_seeds(tmp_path):
    backend = SeededBackend()
    app, client = make(tmp_path, backend)
    body = post_series(client, 4, seed=1000)
    assert len(body["ids"]) == 4 and body["id"] == body["ids"][0]
    assert wait_done(app, client, body["ids"]) == ["done"] * 4
    assert sorted(backend.seeds) == [1000, 1001, 1002, 1003]
    details = [client.get(f"/tasks/{task}", headers=HEADERS).json() for task in body["ids"]]
    assert [item["media_result"]["parameters"]["seed"] for item in details] == [1000, 1001, 1002, 1003]
    assert [item["series"]["index"] for item in details] == [0, 1, 2, 3]
    assert {item["series"]["id"] for item in details} == {body["series_id"]}
    assert all(item["series"]["size"] == 4 for item in details)


def test_same_seed_reproduces_frame_and_graph(tmp_path):
    backend = SeededBackend()
    app, client = make(tmp_path, backend)
    first = post_series(client, 1, seed=4242)["id"]
    second = post_series(client, 1, seed=4242)["id"]
    wait_done(app, client, [first, second])
    images = [client.get(f"/media/{task}/image.png", headers=HEADERS).content for task in (first, second)]
    assert images[0] == images[1]
    options = ComfyOptions.model_validate({"checkpoint": "p.safetensors", "seed": 4242})
    assert ComfyUIProvider.workflow("рыцарь", options, "x") == ComfyUIProvider.workflow("рыцарь", options, "x")


def test_random_seed_when_not_given_and_series_limits(tmp_path):
    backend = SeededBackend()
    app, client = make(tmp_path, backend)
    body = post_series(client, 2)
    with app.state.worker.store.connection() as db:
        seeds = [json.loads(row["options"])["options"]["seed"] for row in db.execute(
            "SELECT options FROM panel_jobs ORDER BY rowid")]
    assert seeds[1] == seeds[0] + 1
    for count in (0, 9):
        assert client.post("/images/tasks", headers=HEADERS, json={
            "provider": "comfyui", "prompt": "x", "series": count, "adult_fictional": True}).status_code == 422
    assert len(body["ids"]) == 2


def test_cancel_series_stops_remaining_frames(tmp_path):
    gate = threading.Event()
    backend = SeededBackend(gate)
    app, client = make(tmp_path, backend)
    body = post_series(client, 4, seed=10)
    worker = app.state.worker
    worker.start()
    try:
        for _ in range(200):
            if client.get(f"/tasks/{body['ids'][0]}", headers=HEADERS).json()["status"] == "running":
                break
            time.sleep(.01)
        cancelled = client.post(f"/images/series/{body['series_id']}/cancel", headers=HEADERS).json()["cancelled"]
        assert set(cancelled) == set(body["ids"])
        gate.set()
        for _ in range(300):
            states = [client.get(f"/tasks/{task}", headers=HEADERS).json()["status"] for task in body["ids"]]
            if "running" not in states and "cancel_requested" not in states:
                break
            time.sleep(.01)
    finally:
        gate.set()
        worker.stop()
    assert states[1:] == ["cancelled"] * 3
    assert backend.seeds in ([], [10])


def test_progress_is_exposed_while_running(tmp_path):
    gate = threading.Event()

    class Slow(SeededBackend):
        def generate_job(self, prompt, reference, options, cancel, stopped, emit):
            emit("comfy_progress", {"value": 14, "max": 25})
            gate.wait(5)
            return frame_png(1), "image/png"

    app, client = make(tmp_path, Slow())
    task = post_series(client, 1, seed=1)["id"]
    worker = app.state.worker
    worker.start()
    try:
        for _ in range(300):
            detail = client.get(f"/tasks/{task}", headers=HEADERS).json()
            if detail.get("progress"):
                break
            time.sleep(.01)
        assert detail["progress"] == {"value": 14, "max": 25}
    finally:
        gate.set()
        worker.stop()


def ws_server(messages):
    """Подставной WebSocket-сервер ComfyUI: рукопожатие и текстовые кадры."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)

    def serve():
        connection, _ = server.accept()
        with connection:
            request = b""
            while b"\r\n\r\n" not in request:
                request += connection.recv(1024)
            key = next(line.split(": ", 1)[1] for line in request.decode().split("\r\n")
                       if line.lower().startswith("sec-websocket-key"))
            accept = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
            connection.sendall(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                               f"Sec-WebSocket-Accept: {accept}\r\n\r\n".encode())
            connection.sendall(b"\x89\x00")  # ping
            for message in messages:
                payload = json.dumps(message).encode()
                header = bytes([0x81, len(payload)]) if len(payload) < 126 else bytes([0x81, 126]) + struct.pack("!H", len(payload))
                connection.sendall(header + payload)
            connection.sendall(b"\x82\x03abc")  # бинарное превью пропускается
            connection.sendall(b"\x88\x00")
            time.sleep(0.2)
    threading.Thread(target=serve, daemon=True).start()
    return server.getsockname()[1]


def test_progress_listener_reads_comfyui_events():
    events = []
    port = ws_server([{"type": "status", "data": {}},
                      {"type": "progress", "data": {"value": 3, "max": 25, "prompt_id": "a"}}])
    with ProgressListener(f"http://127.0.0.1:{port}", "client", events.append):
        for _ in range(100):
            if len(events) == 2:
                break
            time.sleep(0.01)
    assert [event["type"] for event in events] == ["status", "progress"]


@pytest.mark.security
def test_progress_listener_only_local():
    for endpoint in ("http://192.168.1.5:8188", "https://127.0.0.1:8188", "http://localhost:8188"):
        with pytest.raises(ValueError):
            ProgressListener(endpoint, "c", print)
