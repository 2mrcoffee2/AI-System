"""Видеозадачи панели, работающие через общие Store и очередь."""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator
from starlette.background import BackgroundTask

from .comfy_video import VideoOptions, WanVideoProvider
from .managed_media import VIDEO_FILES
from .paths import ProjectPathError, reject_redirects, to_wsl_path
from .tools.base import ToolError
from .tools.workspace import Workspace
from .video_pipeline import (
    EXPORT,
    INPUTS,
    MAX_JOBS,
    BatchSpec,
    JobSpec,
    Pipeline,
    SceneSpec,
    SpeechWorker,
    ToolsSpec,
    WanClips,
    WanSpec,
    random_seed,
)

PROFILE = {"id": "wan-vertical-short", "width": 448, "height": 800, "frames": 33,
           "fps": 24, "steps": 20, "export_width": 1080, "export_height": 1920}
DRAFT_PROFILE = {**PROFILE, "id": "wan-vertical-draft", "width": 320, "height": 576, "frames": 17, "steps": 8}
PROFILES = (PROFILE, DRAFT_PROFILE)
WAN = {item["id"]: WanSpec(**{key: item[key] for key in ("width", "height", "frames", "fps", "steps")})
       for item in PROFILES}
ASR_MODEL = "Systran/faster-whisper-small"
ARTIFACT_LIMIT = 128_000_000


class VideoInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    profile: Literal["wan-vertical-short", "wan-vertical-draft"]
    prompt: str = Field(min_length=1, max_length=2000)
    text: str = Field(min_length=1, max_length=4000)
    negative: str = Field(default="", max_length=2000)
    seed: StrictInt | None = Field(default=None, ge=0, le=2**53 - 1)

    @field_validator("text")
    @classmethod
    def english_voice(cls, value):
        if any(char.isalpha() and not unicodedata.name(char, "").startswith("LATIN ") for char in value):
            raise ValueError("Введите английский текст для озвучки голосом af_heart.")
        return value


class VideoStart(VideoInput):
    project_id: str = Field(min_length=1, max_length=80)


class VideoBatch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    project_id: str = Field(min_length=1, max_length=80)
    jobs: list[VideoInput] = Field(min_length=1, max_length=MAX_JOBS)


class StopVideo:
    def __init__(self, cancel, stop):
        self.cancel = cancel
        self.stop = stop

    def is_set(self):
        return self.cancel.is_set() or self.stop.is_set()

    def wait(self, seconds):
        deadline = time.monotonic() + seconds
        while not self.is_set() and (remaining := deadline - time.monotonic()) > 0:
            self.cancel.wait(min(remaining, 0.2))
        return self.is_set()


def diagnostic(ok, success, error):
    return {"status": "unknown" if ok is None else "ready" if ok else "unavailable",
            "message": success if ok else error}


def command(args):
    try:
        result = subprocess.run(args, check=False, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=5)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def cached_model(cache, repo, files):
    slug = "models--" + repo.replace("/", "--")
    for folder in cache.glob("hub/" + slug + "/snapshots/*"):
        if all((folder / name).is_file() for name in files):
            return True
    return False


class PanelVideo:
    def __init__(self, worker):
        self.worker = worker
        self.media = worker.media
        self.cfg = worker.router.cfg.video
        self.managed = self.media.managed
        self.staging = Path(self.cfg.staging_root or worker.data_dir / "video-work").expanduser().absolute()

    def project(self, project_id):
        try:
            if project_id is not None:
                return self.media.project(project_id)
        except KeyError:
            pass
        except PermissionError as error:
            raise HTTPException(403, str(error)) from error
        raise HTTPException(404, "Проект не найден")

    def require_scope(self, task, project_id):
        if not project_id or task["project_id"] != project_id or task["kind"] != "video":
            raise HTTPException(404, "Видеозадача не найдена")
        self.project(project_id)

    def provider(self):
        return WanVideoProvider(self.worker.router.cfg.comfyui)

    def comfy_checks(self):
        comfy = self.worker.router.cfg.comfyui
        online = False
        weights = nodes = None
        weight_message = "Список моделей Wan недоступен. Проверьте подключение к ComfyUI"
        node_message = "Список узлов Wan недоступен. Проверьте подключение к ComfyUI"
        message = "Включите локальный ComfyUI в конфигурации панели"
        if comfy.enabled:
            try:
                caps = self.provider().capabilities(include_graph=True)
                online = caps["online"]
                if online:
                    options = VideoOptions()
                    if caps["weights_known"]:
                        missing = [name for name, field in (
                            (options.diffusion_model, "diffusion_models"),
                            (options.vae, "vaes"), (options.text_encoder, "text_encoders"),
                        ) if name not in caps[field]]
                        weights = not missing
                        weight_message = "ComfyUI не видит веса: " + ", ".join(missing)
                    missing_nodes = list(caps["missing_nodes"])
                    if options.sampler not in caps["samplers"]:
                        missing_nodes.append("семплер " + options.sampler)
                    nodes = not missing_nodes
                    node_message = "В ComfyUI отсутствуют: " + ", ".join(missing_nodes)
            except ValueError:
                pass
            message = "ComfyUI не ответил на /system_stats или недоступен по локальному URL"
        return {
            "comfyui": diagnostic(online, "Локальный ComfyUI доступен", message),
            "wan_weights": diagnostic(weights, "Веса Wan найдены", weight_message),
            "wan_nodes": diagnostic(nodes, "Узлы и семплер установлены", node_message),
        }

    def speech_checks(self):
        code = ("import importlib.util as u,json; "
                "print(json.dumps({n: u.find_spec(n) is not None for n in "
                "('kokoro','faster_whisper','soundfile','numpy')}))")
        raw = command([self.cfg.worker_python, "-I", "-c", code]) if self.cfg.worker_python else None
        try:
            modules = json.loads(raw or "null")
        except ValueError:
            modules = None
        cache = None
        if self.cfg.hf_home:
            try:
                cache = (to_wsl_path(self.cfg.hf_home) if self.cfg.worker_kind == "windows"
                         else Path(self.cfg.hf_home).expanduser())
            except ProjectPathError:
                pass
        audio = modules and modules.get("soundfile") and modules.get("numpy")
        kokoro = audio and modules.get("kokoro") and cache and cached_model(
            cache, "hexgrad/Kokoro-82M", ("kokoro-v1_0.pth", "config.json", "voices/af_heart.pt"))
        asr = audio and modules.get("faster_whisper") and cache and cached_model(
            cache, ASR_MODEL, ("model.bin", "config.json", "tokenizer.json"))
        return {
            "worker": diagnostic(modules is not None, "Интерпретатор отвечает",
                                 "Укажите рабочий video.worker_python"),
            "kokoro": diagnostic(None if modules is None else bool(kokoro), "Kokoro и голос af_heart доступны",
                                 "Проверьте Kokoro, зависимости и локальный кэш video.hf_home"),
            "asr": diagnostic(None if modules is None else bool(asr), "faster-whisper и модель small доступны",
                              "Проверьте faster-whisper, зависимости и локальный кэш video.hf_home"),
        }

    def check_storage(self, project):
        try:
            root = self.managed.root(project["windows_path"])
            if (root / "video").exists() or (root / "video").is_symlink():
                with self.managed.directory(project["windows_path"], "video") as fd:
                    if not os.access(f"/proc/self/fd/{fd}", os.W_OK | os.X_OK):
                        return False
            elif not os.access(root, os.W_OK | os.X_OK):
                return False
            reject_redirects(self.staging)
            if self.cfg.worker_kind == "windows" and self.staging.parts[:2] != ("/", "mnt"):
                return False
            parent = next(path for path in (self.staging, *self.staging.parents) if path.exists())
            return parent.is_dir() and os.access(parent, os.W_OK | os.X_OK)
        except (OSError, ProjectPathError):
            return False

    def capabilities(self, project):
        encoders = command([self.cfg.ffmpeg, "-hide_banner", "-encoders"]) or ""
        filters = command([self.cfg.ffmpeg, "-hide_banner", "-filters"]) or ""
        return self.comfy_checks() | self.speech_checks() | {
            "ffmpeg": diagnostic(all(re.search(r"\b" + name + r"\b", value) for name, value in (
                ("libx264", encoders), ("aac", encoders), ("ass", filters))),
                "FFmpeg поддерживает H.264, AAC и ASS", "Нужен FFmpeg с libx264, AAC и libass"),
            "ffprobe": diagnostic(command([self.cfg.ffprobe, "-version"]) is not None,
                                  "FFprobe доступен", "FFprobe недоступен"),
            "storage": diagnostic(self.check_storage(project), "Каталоги доступны для записи",
                                  "Проверьте папку проекта и video.staging_root"),
        }

    def enqueue(self, project_id, inputs, batch_id=None):
        project = self.project(project_id)
        blockers = [item["message"] for item in self.capabilities(project).values() if item["status"] != "ready"]
        if blockers:
            raise HTTPException(503, " · ".join(blockers))
        jobs = [(item.prompt, "", {"batch_id": batch_id, "windows_path": project["windows_path"],
                                   "input": item.model_dump()}, None) for item in inputs]
        try:
            return self.worker.enqueue_many(project_id, "video", jobs)
        except ValueError as error:
            raise HTTPException(403, str(error)) from error

    def status(self, task):
        task_id = task["id"]
        progress = self.media.latest(task_id, "video_progress") or {"stage": None, "progress": None}
        error = self.media.latest(task_id, "video_error")
        submitted = self.media.latest(task_id, "comfy_submission") or {}
        with self.worker.store.connection() as db:
            row = db.execute("SELECT json_extract(options,'$.batch_id') FROM panel_jobs WHERE task_id=?",
                             (task_id,)).fetchone()
        if task["status"] == "interrupted":
            detail = " Предыдущее задание может оставаться в ComfyUI." if progress["stage"] == "wan" else ""
            error = {"code": "interrupted", "message": "Панель остановилась на этом этапе. "
                                                       "Автоматический повтор отключён." + detail}
        cancellation = self.media.latest(task_id, "comfy_cancel") or {}
        unconfirmed = cancellation.get("mode") in {"pending_only", "unknown"}
        if task["status"] == "cancelled" and progress["stage"] == "wan" and not cancellation:
            unconfirmed = (self.media.latest(task_id, "recovery") or {}).get("status") == "cancelled"
        if task["status"] == "cancelled" and unconfirmed:
            error = {"code": "cancel_unconfirmed", "message": "Отмена в AgentOS завершена. "
                                                             "Выполняющийся Wan мог продолжить работу в ComfyUI."}
        return {**progress, "error": error, "batch_id": row[0] if row else None,
                "prompt_id": submitted.get("prompt_id"), "result": self.result(task)}

    def result(self, task):
        return self.media.latest(task["id"], "video_result") if task["status"] == "done" else None

    def run(self, task, options, cancel):
        task_id = task["id"]
        stop = StopVideo(cancel, self.worker.stop_event)
        latest = None

        def stage(name, progress=None):
            nonlocal latest
            if stop.is_set():
                raise InterruptedError("Задание остановлено")
            if (name, progress) != latest:
                latest = (name, progress)
                if progress is None or progress in {0, 1}:
                    self.media.event(task_id, "stage", {"stage": name})
                self.media.event(task_id, "video_progress", {"stage": name, "progress": progress})

        def emit(name, payload):
            self.media.event(task_id, name, payload)

        try:
            stage("preflight")
            project = self.project(task["project_id"])
            if project["windows_path"] != options["windows_path"] or not self.check_storage(project):
                raise PipelineFailure("storage", "Папка проекта изменилась или недоступна.")
            root = self.staging / task_id
            reject_redirects(root)
            root.mkdir(mode=0o700, parents=True, exist_ok=False)
            item = VideoInput.model_validate(options["input"])
            scene = SceneSpec(prompt=item.prompt, negative=item.negative,
                              seed=random_seed() if item.seed is None else item.seed)
            job = JobSpec(id=task_id, text=item.text, scenes=[scene], wan=WAN[item.profile], output="job")
            tools = ToolsSpec(**self.cfg.model_dump(exclude={"staging_root"}))
            spec = BatchSpec(root=str(root), tools=tools, jobs=[job], asr_model=ASR_MODEL)
            clips = self.clips(root, stop, stage, emit)
            speech = SpeechWorker(tools, root, is_cancelled=stop.is_set, offline=True)
            pipeline = Pipeline(spec, clips=clips, worker=speech, on_stage=stage, is_cancelled=stop.is_set)
            try:
                finished = pipeline.run_job(job, resume=False)
            finally:
                speech.close()
            if stop.is_set():
                return "interrupted"
            if finished.status != "done":
                raise pipeline_failure(latest[0], finished.error)
            publish_started = time.monotonic()
            stage("publish")
            result = self.publish(task, options, finished, stage)
            result["timings_s"]["publish"] = round(time.monotonic() - publish_started, 3)
            emit("video_result", result)
            stage("done", 1)
            return "done"
        except InterruptedError:
            return "interrupted"
        except PipelineFailure as error:
            emit("video_error", {"code": error.code, "message": str(error)})
        except (HTTPException, OSError, ProjectPathError, ValueError, RuntimeError, LookupError,
                httpx.HTTPError, ToolError, TypeError):
            step = latest[0] if latest else "preflight"
            emit("video_error", {"code": step, "message": "Не удалось завершить этап «" + step + "»."})
        return "failed"

    def clips(self, root, stop, stage, emit):
        return WanClips(self.provider(), self.worker.gpu, root / "graphs", cancel=stop,
                        on_wait=lambda _: stage("gpu_wait"), on_event=emit, on_generation=lambda: stage("wan"))

    def publish(self, task, options, finished, stage):
        task_id = task["id"]
        manifest = Path(finished.manifest)
        reject_redirects(manifest.parent)
        workspace = Workspace(manifest.parent, create=False)
        with workspace.open_file(manifest.name) as stream:
            data = json.load(stream)
        clip = data["клипы"][0]
        probe = data["ffprobe"]
        video = next(stream for stream in probe["streams"] if stream["codec_type"] == "video")
        generation = {"width": clip["ширина"], "height": clip["высота"], "frames": clip["кадров"],
                      "fps": clip["fps"], "steps": clip["шагов"], "seed": clip["seed"]}
        export = {"width": video["width"], "height": video["height"],
                  "fps": PROFILE["fps"], "duration_s": float(probe["format"]["duration"])}
        timings = {key: round(item.seconds, 3) for key, item in zip(
            ("wan", "tts", "asr", "assembly"), finished.stages, strict=True)}
        data.update(task_id=task_id, project_id=task["project_id"], batch_id=options["batch_id"],
                    prompt_id=clip["prompt_id"], generation=generation, export=export, timings_s=timings)
        suffix = Path(clip["файл ComfyUI"]).suffix.lower()
        files = {
            "clip": ("wan-clip" + suffix, manifest.parent / INPUTS / "сцена 1.mp4"),
            "video": ("video.mp4", Path(finished.output)),
            "voice": ("voice.wav", manifest.parent / INPUTS / "голос.wav"),
            "subtitles": ("subtitles.srt", manifest.parent / INPUTS / "субтитры.srt"),
            "ffprobe": ("ffprobe.json", manifest.parent / EXPORT / "ffprobe.json"),
            "manifest": ("manifest.json", manifest),
        }
        query = urlencode({"project_id": task["project_id"]})
        artifacts = {}
        for key, (name, path) in files.items():
            stage("publish")
            if name not in VIDEO_FILES:
                raise ValueError("Неизвестный формат клипа")
            if key == "manifest":
                payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
            else:
                with workspace.open_file(path.relative_to(manifest.parent).as_posix(), "rb") as stream:
                    payload = stream.read(ARTIFACT_LIMIT + 1)
            if not payload or len(payload) > ARTIFACT_LIMIT:
                raise ValueError("Превышен лимит видеоартефакта")
            self.managed.publish(task_id, options["windows_path"], name, payload)
            url = f"/video/tasks/{task_id}/files/{name}?{query}"
            artifacts[key] = {"name": name, "download_url": url + "&download=true"}
            if key in {"clip", "video"}:
                artifacts[key]["preview_url"] = url
        return {"generation": generation, "export": export, "artifacts": artifacts, "timings_s": timings}


class PipelineFailure(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def pipeline_failure(stage, error):
    if error.startswith("WanSubmissionUnknown:"):
        return PipelineFailure("wan_submission_unknown", "ComfyUI мог принять граф. Повторный POST не отправлен.")
    if error.startswith("TimeoutError:"):
        return PipelineFailure("timeout", "Истёк лимит выполнения этапа.")
    messages = {
        "gpu_wait": "Не удалось дождаться блокировки GPU.",
        "wan": "Не удалось получить проверенный клип. Проверьте историю ComfyUI и FFprobe.",
        "tts": "Не удалось получить WAV от Kokoro. Проверьте локальный кэш и процесс озвучки.",
        "asr": "Не удалось получить субтитры. Проверьте FFmpeg, локальную модель ASR и процесс распознавания.",
        "assembly": "FFmpeg или FFprobe не подтвердили итоговый ролик.",
    }
    return PipelineFailure(stage, messages.get(stage, "Видеопайплайн завершился ошибкой на этом этапе."))


def video_file(stream, name, range_header, download):
    size = os.fstat(stream.fileno()).st_size
    offset, end = 0, size - 1
    video = name.endswith((".mp4", ".webm"))
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="{name}"'
    if video:
        headers["Accept-Ranges"] = "bytes"
    partial = video and range_header is not None
    if partial:
        match = re.fullmatch(r"bytes=(\d{0,18})-(\d{0,18})", range_header)
        if match and (match[1] or match[2]):
            if match[1]:
                offset = int(match[1])
                end = min(end, int(match[2])) if match[2] else end
            else:
                offset = max(0, size - int(match[2]))
        else:
            offset = size
        if not 0 <= offset <= end < size:
            stream.close()
            raise HTTPException(416, "Недопустимый диапазон", headers={"Content-Range": f"bytes */{size}"})
        headers["Content-Range"] = f"bytes {offset}-{end}/{size}"
    length = end - offset + 1
    headers["Content-Length"] = str(length)
    mime = {
        ".mp4": "video/mp4", ".webm": "video/webm", ".wav": "audio/wav",
        ".srt": "application/x-subrip", ".json": "application/json",
    }[Path(name).suffix]

    def chunks():
        remaining = length
        try:
            stream.seek(offset)
            while remaining and (block := stream.read(min(65_536, remaining))):
                remaining -= len(block)
                yield block
        finally:
            stream.close()

    return StreamingResponse(chunks(), status_code=206 if partial else 200, media_type=mime,
                             headers=headers, background=BackgroundTask(stream.close))


def video_routes(worker, authorize):
    routes = APIRouter(prefix="/video", dependencies=[Depends(authorize)])
    video = worker.video

    @routes.get("/capabilities")
    def capabilities(project_id: str):
        checks = video.capabilities(video.project(project_id))
        return {"ready": all(item["status"] == "ready" for item in checks.values()),
                "max_batch": MAX_JOBS, "profiles": PROFILES, "checks": checks}

    @routes.post("/tasks", status_code=201)
    def enqueue(value: VideoStart):
        return {"id": video.enqueue(value.project_id, [VideoInput.model_validate(
            value.model_dump(exclude={"project_id"}))])[0]}

    @routes.post("/batches", status_code=201)
    def enqueue_batch(value: VideoBatch):
        batch_id = uuid.uuid4().hex
        return {"batch_id": batch_id, "ids": video.enqueue(value.project_id, value.jobs, batch_id)}

    @routes.get("/gallery")
    def gallery(project_id: str, limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0)):
        video.project(project_id)
        with worker.store.connection() as db:
            rows = db.execute("""SELECT id, created, status FROM tasks WHERE project_id=? AND kind='video'
                AND status='done' AND archived=0 ORDER BY created DESC, rowid DESC LIMIT ? OFFSET ?""",
                              (project_id, limit, offset)).fetchall()
        items = []
        for row in rows:
            result = video.result(row)
            entry = video.managed.entry(row["id"], "video.mp4")
            if result and entry and entry["ready"] and video.managed.exists(entry):
                items.append({"id": row["id"], "created": row["created"], "result": result})
        return {"items": items}

    @routes.get("/tasks/{task_id}/files/{name}")
    def artifact(task_id: str, name: str, project_id: str, request: Request, download: bool = False):
        try:
            task = worker.store.task(task_id)
        except KeyError as error:
            raise HTTPException(404, "Видеозадача не найдена") from error
        video.require_scope(task, project_id)
        result = video.result(task)
        if result and name in VIDEO_FILES and any(item["name"] == name for item in result["artifacts"].values()):
            entry = video.managed.entry(task_id, name)
            if entry and entry["ready"] and entry["folder"] == "video":
                try:
                    stream = video.managed.open_video(entry)
                except (OSError, ProjectPathError) as error:
                    raise HTTPException(404, "Видеоартефакт недоступен") from error
                return video_file(stream, name, request.headers.get("range"), download)
        raise HTTPException(404, "Видеоартефакт не найден")

    return routes
