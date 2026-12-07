#!/usr/bin/env python3
"""Подставной backend Video Studio для браузерной проверки панели.

Только для разработки: файл лежит в tests/ и не входит в пакет `agentos`,
поэтому в рабочую сборку панели он не попадает. Контракт — docs/VIDEO_WEB.md.

Запуск:
    python3 tests/e2e/video_stub.py --port 18766 --token stub-token

Сценарии переключаются без перезапуска:
    GET /stub/control?ready=0        среда не готова (FFmpeg и ComfyUI недоступны)
    GET /stub/control?ready=1        среда готова
    GET /stub/control?empty=1        пустой проект: галерея без роликов
    GET /stub/control?speed=0.3      шаг этапа в секундах

Задание со словом «fail» в сцене завершается ошибкой: так проверяется отказ
одного ролика в пакете.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[2]
PANEL = ROOT / "agentos" / "panel.html"
STATIC = ROOT / "agentos" / "panel" / "static"
PAGE_POLICY = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob:; "
               "media-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
               "form-action 'none'; frame-ancestors 'none'")
TYPES = {".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".txt": "text/plain; charset=utf-8", ".woff2": "font/woff2"}
STAGES = ["preflight", "gpu_wait", "wan", "tts", "asr", "assembly", "publish", "done"]
PROFILE = {"id": "wan-vertical-short", "width": 448, "height": 800, "frames": 33, "fps": 24,
           "steps": 20, "export_width": 1080, "export_height": 1920}
PROJECTS = [
    {"id": "shop", "name": "shop", "windows_path": "D:\\Projects\\shop",
     "wsl_path": "/home/u/.local/share/agentos/projects/shop", "mode_sync": "mirror",
     "privacy": "confidential", "created": "2026-11-27T09:00:00Z", "archived": 0,
     "active_tasks": 0, "available": True, "sync": "ready"},
    {"id": "clips", "name": "clips", "windows_path": "D:\\Video\\clips",
     "wsl_path": "/home/u/.local/share/agentos/projects/clips", "mode_sync": "mirror",
     "privacy": "open", "created": "2026-11-27T09:00:00Z", "archived": 0,
     "active_tasks": 0, "available": True, "sync": "ready"},
]


def sample_mp4(target: Path) -> Path:
    """Настоящий вертикальный MP4 для проверки воспроизведения и перемотки."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        return target
    if shutil.which("ffmpeg"):
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                        "-i", "testsrc=size=1080x1920:rate=24:duration=6",
                        "-f", "lavfi", "-i", "anullsrc=channel_layout=mono:sample_rate=24000",
                        "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                        "-movflags", "+faststart", str(target)], check=True)
    else:
        target.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 4096)
    return target


class World:
    """Изменяемое состояние подставного backend."""

    def __init__(self, media: Path) -> None:
        self.ready = True
        self.empty = False
        self.speed = 0.6
        self.media = media
        self.tasks: dict[str, dict] = {}
        self.batches: dict[str, list[str]] = {}
        self.sequence = 0
        self.drafts: dict[str, dict] = {}
        self.lock = threading.Lock()

    def checks(self) -> dict:
        ok = {"status": "ready", "message": "готово"}
        if self.ready:
            return {name: dict(ok) for name in ("comfyui", "wan_weights", "wan_nodes", "ffmpeg",
                                                "ffprobe", "worker", "kokoro", "asr", "storage")}
        broken = {
            "comfyui": {"status": "unavailable", "message": "ComfyUI не отвечает на 127.0.0.1:8188"},
            "wan_weights": {"status": "unknown", "message": "Проверка требует подключения к ComfyUI"},
            "wan_nodes": {"status": "unknown", "message": "Проверка требует подключения к ComfyUI"},
            "ffmpeg": {"status": "unavailable", "message": "FFmpeg не найден в PATH"},
            "ffprobe": {"status": "unavailable", "message": "FFprobe не найден в PATH"},
            "worker": dict(ok), "kokoro": {"status": "unavailable", "message": "Процесс озвучки не запущен"},
            "asr": dict(ok), "storage": dict(ok),
        }
        return broken

    def create(self, project: str, job: dict, batch: str | None = None) -> str:
        task_id = uuid.uuid4().hex[:16]
        with self.lock:
            self.tasks[task_id] = {
                "id": task_id, "project_id": project, "kind": "video", "status": "queued",
                "request": job.get("prompt", ""), "created": "2026-11-27T10:00:00Z", "archived": 0,
                "approvals": [], "stage_index": -1, "started": time.monotonic(), "batch_id": batch,
                "fails": "fail" in job.get("prompt", "").casefold(), "seed": job.get("seed", 1274),
                # Слово «autocancel» в сцене отменяет задание само: так проверяется показ
                # отмены там, где диалог подтверждения недоступен проверяющему браузеру.
                "cancelled": "autocancel" in job.get("prompt", "").casefold(), "cancel_step": 1,
            }
        return task_id

    def advance(self, task: dict) -> None:
        """Перевести задачу на этап, соответствующий прошедшему времени."""
        if task["status"] in {"done", "failed", "cancelled"}:
            return
        step = int((time.monotonic() - task["started"]) / max(self.speed, 0.05))
        if task["cancelled"]:
            if step >= task["cancel_step"] + 1:
                task["status"] = "cancelled"
            return
        index = min(step, len(STAGES) - 1)
        task["stage_index"] = index
        task["status"] = "running" if index >= 0 else "queued"
        if task["fails"] and index >= 2:
            task["status"] = "failed"
            task["stage_index"] = 2
            return
        if index >= len(STAGES) - 1:
            task["status"] = "done"

    def view(self, task: dict) -> dict:
        self.advance(task)
        index = task["stage_index"]
        stage = STAGES[index] if index >= 0 else None
        video = {"stage": stage, "progress": None, "error": None,
                 "batch_id": task["batch_id"], "prompt_id": None, "result": None}
        if stage == "wan":
            video["progress"] = 0.45
        if task["status"] == "failed":
            video["stage"] = "wan"
            video["error"] = {"code": "wan_failed",
                              "message": "ComfyUI вернул пустой результат для сцены"}
        result = None
        if task["status"] == "done":
            result = self.result(task["id"], task["project_id"], task["seed"])
            video["stage"] = "done"
        status = task["status"]
        if task["cancelled"] and status not in {"cancelled", "done"}:
            status = "cancel_requested"
        return {"id": task["id"], "project_id": task["project_id"], "kind": "video",
                "status": status, "ui_status": status, "request": task["request"],
                "created": task["created"], "archived": 0, "approvals": [],
                "video": {**video, "result": result}, "result": result}

    @staticmethod
    def result(task_id: str, project: str, seed: int) -> dict:
        base = f"/video/tasks/{task_id}/files/"
        tail = f"?project_id={project}"
        def artifact(name: str) -> dict:
            return {"name": name, "preview_url": base + name + tail,
                    "download_url": base + name + tail + "&download=true"}
        return {
            "generation": {**{k: PROFILE[k] for k in ("width", "height", "frames", "fps", "steps")}, "seed": seed},
            "export": {"width": 1080, "height": 1920, "fps": 24, "duration_s": 6.0},
            "artifacts": {"clip": artifact("wan-clip.mp4"), "video": artifact("video.mp4"),
                          "ffprobe": artifact("ffprobe.json"), "manifest": artifact("manifest.json")},
            "timings_s": {"wan": 80.1, "tts": 3.2, "asr": 4.1, "assembly": 2.7, "publish": 0.2},
        }

    def gallery(self, project: str) -> list[dict]:
        if self.empty:
            return []
        items = []
        for task in list(self.tasks.values()):
            if task["project_id"] != project:
                continue
            view = self.view(task)
            if view["status"] == "done":
                items.append({"id": task["id"], "created": task["created"], "result": view["result"]})
        return items


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    world: World
    token: str

    def log_message(self, *_args) -> None:  # тише в консоли
        return

    # ---------- отправка ----------

    def send_json(self, body, status: int = 200) -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def send_file(self, path: Path, media_type: str, headers: dict[str, str] | None = None) -> None:
        raw = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", media_type)
        self.send_header("Content-Length", str(len(raw)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(raw)

    def send_media(self, path: Path, download: bool, name: str) -> None:
        """Отдать MP4 с поддержкой Range: перемотка работает и по прямому запросу."""
        raw = path.read_bytes()
        start, end = 0, len(raw) - 1
        status = 200
        header = self.headers.get("Range", "")
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", header.strip()) if header else None
        if match:
            first, last = match.group(1), match.group(2)
            start = int(first) if first else max(0, len(raw) - int(last or 0))
            end = int(last) if last and first else end
            end = min(end, len(raw) - 1)
            status = 206
        chunk = raw[start:end + 1]
        self.send_response(status)
        self.send_header("Content-Type", "application/json" if name.endswith(".json") else "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(len(chunk)))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(raw)}")
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
        self.end_headers()
        self.wfile.write(chunk)

    def send_events(self, frames: list[dict]) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        for frame in frames:
            self.wfile.write(b"event: update\ndata: " + json.dumps(frame).encode("utf-8") + b"\n\n")
        self.wfile.flush()

    # ---------- маршруты ----------

    def authorized(self) -> bool:
        return self.headers.get("Authorization", "") == "Bearer " + self.token

    def do_GET(self) -> None:
        self.route("GET")

    def do_POST(self) -> None:
        self.route("POST")

    def do_PUT(self) -> None:
        self.route("PUT")

    def do_DELETE(self) -> None:
        self.route("DELETE")

    def body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except ValueError:
            return {}

    def route(self, method: str) -> None:
        world = self.world
        parts = urlsplit(self.path)
        path, query = parts.path, parse_qs(parts.query)
        project = (query.get("project_id") or [None])[0]
        if path == "/favicon.ico":
            # Браузер просит значок сам; без ответа в консоли появляется посторонняя ошибка.
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None
        if path == "/" or path.startswith("/static/"):
            return self.static(path)
        if path == "/stub/control":
            if "ready" in query:
                world.ready = query["ready"][0] == "1"
            if "empty" in query:
                world.empty = query["empty"][0] == "1"
            if "speed" in query:
                world.speed = float(query["speed"][0])
            return self.send_json({"ready": world.ready, "empty": world.empty, "speed": world.speed})
        if not self.authorized():
            print(f"401 {method} {path}", flush=True)
            return self.send_json({"detail": "Нужен токен панели"}, 401)
        body = self.body() if method in {"POST", "PUT"} else {}

        if path == "/status":
            return self.send_json({"backend": "ok", "ollama": "доступна"})
        if path == "/status/roles":
            return self.send_json({"coder": True, "fast": True, "heavy": True, "vision": False})
        if path == "/preferences":
            return self.send_json({"roles": {"coder": {"model": "qwen2.5-coder:7b"}}, "cloud_enabled": False,
                                   "sandbox": "docker", "secrets_configured": {"AGENTOS_PANEL_TOKEN": True}})
        if path == "/projects":
            return self.send_json(PROJECTS)
        if path == "/worker":
            running = sum(1 for task in world.tasks.values() if world.view(task)["status"] == "running")
            return self.send_json({"alive": True, "state": "idle", "counts": {"queued": 0, "running": running}})
        if path == "/system/status":
            comfy = ("ok", "работает") if world.ready else ("warn", "недоступен")
            return self.send_json({"checked_at": "2026-11-27T10:00:00Z", "services": [
                {"id": "ollama", "name": "Ollama", "state": "ok", "detail": "работает", "fix": None, "command": None},
                {"id": "docker", "name": "Docker", "state": "ok", "detail": "работает", "fix": None, "command": None},
                {"id": "comfyui", "name": "ComfyUI", "state": comfy[0], "detail": comfy[1],
                 "fix": None if world.ready else "Запустите ComfyUI", "command": None},
            ]})
        if path == "/system/stats":
            return self.send_json({"tasks": 0, "outcomes": {}, "success_rate": None, "duration_median_s": None,
                                   "tokens_per_task": None, "retries_per_task": None, "strategy_changes": 0,
                                   "stages": {}, "roles": {}})
        if path == "/activity":
            return self.send_json({"running": [], "recent": [], "approvals": [], "queued": []})
        if path == "/activity/events":
            return self.send_events([{"running": [], "recent": [], "approvals": [], "queued": []}])
        if path == "/stacks":
            return self.send_json({"default": "python", "templates": ["empty", "python"],
                                   "stacks": [{"name": "python", "title": "Python"}], "planned": [],
                                   "unity": {"version": "2022.3", "references": {"source": "stubs", "title": "заглушки",
                                                                                "detail": "", "configured": False,
                                                                                "game_behavior_checked": False}}})
        if path == "/chats":
            return self.send_json([])
        if path in {"/images/providers"}:
            return self.send_json({"providers": []})
        if path in {"/images/gallery", "/images/trash", "/tasks"}:
            return self.send_json([])
        if path == "/images/safety":
            return self.send_json({"warning": ""})
        if path == "/art-consent":
            return self.send_json({"project_id": project, "confirmed": False, "confirmed_at": None, "text": ""})
        draft = re.fullmatch(r"/projects/([^/]+)/ui-state(?:/([^/]+))?", path)
        if draft:
            owner, section = draft.group(1), draft.group(2)
            world.drafts.setdefault(owner, {})
            if method == "PUT":
                world.drafts[owner][section] = body
                return self.send_json({"saved": True})
            return self.send_json(world.drafts[owner])
        if re.fullmatch(r"/projects/[^/]+/(overview|files|changes|memory|use)", path):
            if path.endswith("/files"):
                return self.send_json({"path": "", "entries": []})
            if path.endswith("/changes"):
                return self.send_json({"digest": "d", "changes": []})
            if path.endswith("/memory"):
                return self.send_json({"enabled": False, "notes": []})
            return self.send_json({})

        # ---------- видео ----------
        if path == "/video/capabilities":
            if not project:
                return self.send_json({"detail": "Нужен проект"}, 422)
            return self.send_json({"ready": world.ready, "max_batch": 3, "profiles": [PROFILE],
                                   "checks": world.checks()})
        if path == "/video/tasks" and method == "POST":
            return self.create_tasks(body, [body])
        if path == "/video/batches" and method == "POST":
            jobs = body.get("jobs") or []
            if not 1 <= len(jobs) <= 3:
                return self.send_json({"detail": "Пакет принимает от одного до трёх заданий"}, 422)
            return self.create_tasks(body, jobs, batch=True)
        if path == "/video/gallery":
            if not project:
                return self.send_json({"detail": "Нужен проект"}, 422)
            return self.send_json({"items": world.gallery(project)})
        files = re.fullmatch(r"/video/tasks/([^/]+)/files/([A-Za-z0-9._-]+)", path)
        if files:
            task = world.tasks.get(files.group(1))
            if not task or task["project_id"] != project:
                return self.send_json({"detail": "Задача не найдена"}, 404)
            name = files.group(2)
            if name.endswith(".json"):
                return self.send_json(world.result(task["id"], project, task["seed"]))
            return self.send_media(world.media, (query.get("download") or [""])[0] == "true", name)

        task_route = re.fullmatch(r"/tasks/([^/]+)(/events|/cancel|/steps)?", path)
        if task_route:
            task = world.tasks.get(task_route.group(1))
            if not task or (project and task["project_id"] != project):
                return self.send_json({"detail": "Задача не найдена"}, 404)
            suffix = task_route.group(2)
            if suffix == "/cancel" and method == "POST":
                task["cancelled"] = True
                task["cancel_step"] = int((time.monotonic() - task["started"]) / max(world.speed, 0.05))
                return self.send_json({"ok": True})
            if suffix == "/steps":
                return self.send_json([])
            if suffix == "/events":
                view = world.view(task)
                world.sequence += 1
                return self.send_events([{"task_id": task["id"], "sequence": world.sequence,
                                          "component": "video_progress",
                                          "payload": json.dumps({"stage": view["video"]["stage"],
                                                                 "progress": view["video"]["progress"]})}])
            return self.send_json(world.view(task))
        return self.send_json({"detail": "Not Found"}, 404)

    def create_tasks(self, body: dict, jobs: list[dict], batch: bool = False):
        world = self.world
        project = body.get("project_id")
        if not project or project not in {item["id"] for item in PROJECTS}:
            return self.send_json({"detail": "Нужен зарегистрированный проект"}, 404)
        if not world.ready:
            return self.send_json({"detail": "Среда не готова: FFmpeg не найден в PATH"}, 503)
        for job in jobs:
            if not (job.get("prompt") or "").strip() or not (job.get("text") or "").strip():
                return self.send_json({"detail": "Сцена и текст озвучки обязательны"}, 422)
        batch_id = uuid.uuid4().hex[:12] if batch else None
        ids = [world.create(project, job, batch_id) for job in jobs]
        if batch:
            world.batches[batch_id] = ids
            return self.send_json({"batch_id": batch_id, "ids": ids}, 201)
        return self.send_json({"id": ids[0]}, 201)

    def static(self, path: str) -> None:
        if path == "/":
            return self.send_file(PANEL, "text/html; charset=utf-8",
                                  {"Content-Security-Policy": PAGE_POLICY, "Cache-Control": "no-cache"})
        name = path[len("/static/"):]
        if not re.fullmatch(r"(?:vendor/)?[a-z0-9][a-z0-9_-]*(?:\.[a-z0-9_-]+)*\.(css|js|txt|woff2)", name):
            return self.send_json({"detail": "Файл не найден"}, 404)
        target = STATIC / name
        if not target.is_file():
            return self.send_json({"detail": "Файл не найден"}, 404)
        return self.send_file(target, TYPES[target.suffix], {"Cache-Control": "no-cache"})


def main() -> None:
    parser = argparse.ArgumentParser(description="Подставной backend Video Studio")
    parser.add_argument("--port", type=int, default=18766)
    parser.add_argument("--token", default="stub-token")
    parser.add_argument("--media", default="")
    options = parser.parse_args()
    media = Path(options.media) if options.media else Path(tempfile.gettempdir()) / "agentos-video-stub" / "video.mp4"
    Handler.world = World(sample_mp4(media))
    Handler.token = options.token
    server = ThreadingHTTPServer(("127.0.0.1", options.port), Handler)
    print(f"Подставной Video Studio: http://127.0.0.1:{options.port}/  токен {options.token}")
    print(f"MP4 фикстуры: {media}")
    server.serve_forever()


if __name__ == "__main__":
    main()
