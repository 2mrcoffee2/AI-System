"""Контракт видео-выхода ComfyUI проверяется на изолированном HTTP-сервере."""

import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from uuid import uuid4

import pytest

from agentos.core.config import ComfyUICfg
from agentos.studios.video.comfy_video import (
    VideoOptions,
    WanReferenceError,
    WanSubmissionUnknown,
    WanVideoProvider,
)

CLIP = b"\x00\x00\x00\x18ftypmp42" + b"video" * 8


@contextmanager
def server():
    state = SimpleNamespace(calls=[], body=None, identifier=str(uuid4()), finish=True,
                            offline=False, bad_path=False, missing_node=False, empty=False,
                            queued=False, deleted=False, dynamic=False, ambiguous=False, lost=False,
                            i2v=False, upload_name=None)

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
            state.calls.append(("GET", self.path.split("?")[0]))
            if state.offline:
                self.respond({}, 503)
            elif self.path == "/system_stats":
                self.respond({"system": {"comfyui_version": "0.45.0"}})
            elif self.path == "/object_info/UNETLoader":
                self.respond({"UNETLoader": {"input": {"required": {
                    "unet_name": [["wan2.2_ti2v_5B_fp16.safetensors"]]}}}})
            elif self.path == "/object_info/CLIPLoader":
                self.respond({"CLIPLoader": {"input": {"required": {
                    "clip_name": [["umt5_xxl_fp8_e4m3fn_scaled.safetensors"]]}}}})
            elif self.path == "/object_info/VAELoader":
                self.respond({"VAELoader": {"input": {"required": {
                    "vae_name": [["wan2.2_vae.safetensors"]]}}}})
            elif self.path == "/object_info/KSampler":
                self.respond({"KSampler": {"input": {"required": {"sampler_name": [["uni_pc"]]}}}})
            elif self.path == "/object_info/SaveVideo":
                format_spec = ["COMFY_DYNAMICCOMBO_V3", {}] if state.dynamic else ["COMBO", {}]
                self.respond({} if state.missing_node else
                             {"SaveVideo": {"input": {"required": {"format": format_spec}}}})
            elif self.path == "/object_info/LoadImage":
                self.respond({"LoadImage": {}} if state.i2v else {})
            elif self.path == "/object_info/Wan22ImageToVideoLatent":
                self.respond({"Wan22ImageToVideoLatent": {"input": {
                    "optional": {"start_image": ["IMAGE"]} if state.i2v else {},
                }}})
            elif self.path.startswith("/history/"):
                if not state.finish:
                    self.respond({})
                    return
                prefix = state.body["prompt"]["58"]["inputs"]["filename_prefix"]
                name = "../private.mp4" if state.bad_path else prefix + ("_00001_.mp4" if state.dynamic else "_00001.mp4")
                videos = [] if state.empty else [{"filename": name, "subfolder": "", "type": "output"}]
                self.respond({state.identifier: {"status": {"completed": True},
                                                 "outputs": {"58": {"images" if state.dynamic else "videos": videos}}}})
            elif self.path.startswith("/queue"):
                running = [[0, state.identifier]] if state.queued else []
                if state.ambiguous and not state.lost:
                    running = [[0, state.identifier, state.body["prompt"], {"client_id": state.body["client_id"]}]]
                self.respond({"queue_running": running, "queue_pending": []})
            elif self.path.startswith("/view"):
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(len(CLIP)))
                self.end_headers()
                self.wfile.write(CLIP)
            else:
                self.respond({}, 404)

        def do_POST(self):
            state.calls.append(("POST", self.path.split("?")[0]))
            size = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(size)
            if self.path == "/upload/image":
                name = raw.partition(b'filename="')[2].split(b'"', 1)[0].decode()
                state.upload_name = name
                self.respond({"name": name, "type": "input", "subfolder": ""})
                return
            payload = json.loads(raw or b"{}")
            if self.path == "/prompt":
                state.body = payload
                self.respond({} if state.ambiguous else {"prompt_id": state.identifier})
            elif self.path.startswith("/api/jobs/"):
                self.respond({}, 404)
            elif self.path == "/queue":
                state.deleted = True
                self.respond({})
            else:
                self.respond({}, 404)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    state.endpoint = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        yield state
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def provider(state, **overrides):
    cfg = ComfyUICfg(endpoint=state.endpoint, **overrides)
    return WanVideoProvider(cfg, poll_s=0.01)


def test_graph_is_fixed_and_carries_only_values():
    options = VideoOptions(seed=7, width=704, height=1280, frames=121, steps=30)
    graph = WanVideoProvider.workflow("сцена", "мусор", options, "agentos_video_" + "a" * 24)
    assert {node["class_type"] for node in graph.values()} == {
        "UNETLoader", "CLIPLoader", "VAELoader", "ModelSamplingSD3", "CLIPTextEncode",
        "Wan22ImageToVideoLatent", "KSampler", "VAEDecode", "CreateVideo", "SaveVideo",
    }
    assert graph["6"]["inputs"]["text"] == "сцена"
    assert graph["7"]["inputs"]["text"] == "мусор"
    assert graph["3"]["inputs"]["seed"] == 7
    assert graph["55"]["inputs"]["length"] == 121
    assert graph["57"]["inputs"]["fps"] == options.fps
    assert WanVideoProvider.save_node(graph) == "58"


def test_generate_clip_returns_file_and_prompt_id():
    with server() as state:
        data, clip, graph = provider(state).generate_clip(
            "сцена", "", VideoOptions(seed=11), threading.Event(), lambda *_: None,
        )
    assert data == CLIP
    assert clip.prompt_id == state.identifier
    assert clip.seed == 11 and clip.synthetic is False
    assert graph["3"]["inputs"]["seed"] == 11
    assert state.calls.count(("POST", "/prompt")) == 1


@pytest.mark.parametrize("supported", [False, True])
def test_i2v_upload_only_when_start_image_is_supported(supported):
    with server() as state:
        state.i2v = supported
        args = ("scene", "", VideoOptions(seed=11), threading.Event(), lambda *_: None)
        if not supported:
            with pytest.raises(WanReferenceError, match="start_image"):
                provider(state).generate_clip(*args, reference=b"png")
            assert ("POST", "/prompt") not in state.calls
            assert state.upload_name is None
        else:
            _, _, graph = provider(state).generate_clip(*args, reference=b"png")
            assert graph["55"]["inputs"]["start_image"] == ["59", 0]
            assert graph["59"]["inputs"]["image"] == state.upload_name
            assert state.calls.index(("POST", "/upload/image")) < state.calls.index(("POST", "/prompt"))


def test_missing_weights_rejected_before_submission():
    with server() as state:
        with pytest.raises(ValueError, match="отсутствуют веса"):
            provider(state).generate_clip("сцена", "", VideoOptions(vae="нет.safetensors"),
                                          threading.Event(), lambda *_: None)
        assert ("POST", "/prompt") not in state.calls


@pytest.mark.parametrize("lost", [False, True])
def test_dynamic_save_video_and_ambiguous_post(lost):
    with server() as state:
        state.dynamic = state.ambiguous = True
        state.lost = lost
        wan = provider(state)
        args = ("сцена", "", VideoOptions(), threading.Event(), lambda *_: None)
        if lost:
            with pytest.raises(WanSubmissionUnknown):
                wan.generate_clip(*args)
        else:
            data, clip, graph = wan.generate_clip(*args)
            assert data == CLIP and clip.filename.endswith("_00001_.mp4")
            assert graph["58"]["inputs"]["format.codec"] == "auto"
        assert state.calls.count(("POST", "/prompt")) == 1


def test_missing_save_node_rejected():
    with server() as state:
        state.missing_node = True
        caps = provider(state).capabilities(include_graph=True)
        assert caps["online"] and caps["weights_known"]
        assert "SaveVideo" in caps["missing_nodes"]
        with pytest.raises(ValueError, match="SaveVideo"):
            provider(state).generate_clip("сцена", "", VideoOptions(), threading.Event(),
                                          lambda *_: None)


def test_offline_comfyui_reported():
    with server() as state:
        state.offline = True
        with pytest.raises(LookupError, match="недоступен до отправки графа"):
            provider(state).generate_clip("сцена", "", VideoOptions(), threading.Event(),
                                          lambda *_: None)


@pytest.mark.security
def test_rejects_path_outside_output():
    with server() as state:
        state.bad_path = True
        with pytest.raises(ValueError, match="недопустимый путь"):
            provider(state).generate_clip("сцена", "", VideoOptions(), threading.Event(),
                                          lambda *_: None)


def test_empty_outputs_reported():
    with server() as state:
        state.empty = True
        with pytest.raises(RuntimeError, match="без видеофайла"):
            provider(state).generate_clip("сцена", "", VideoOptions(), threading.Event(),
                                          lambda *_: None)


def test_lost_job_stops_without_resubmission():
    with server() as state:
        state.finish = False
        with pytest.raises(RuntimeError, match="исчезло из истории и очереди"):
            provider(state).generate_clip("сцена", "", VideoOptions(), threading.Event(),
                                          lambda *_: None)
        assert state.calls.count(("POST", "/prompt")) == 1
        assert ("GET", "/queue") in state.calls


def test_timeout_cancels_only_its_own_job():
    with server() as state:
        state.finish = False
        state.queued = True
        wan = provider(state)
        wan.timeout_s = 0.05
        with pytest.raises(TimeoutError, match="Истёк лимит"):
            wan.generate_clip("сцена", "", VideoOptions(), threading.Event(), lambda *_: None)
    assert state.deleted is True
