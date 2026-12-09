"""Видеозадачи панели, работающие через общие Store и очередь."""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import time
import unicodedata
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from PIL import Image
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    ValidationError,
    ValidationInfo,
    field_validator,
)
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from ..core.bitmaps import MAX_UPLOAD, decode_bitmap
from ..core.managed_media import VIDEO_FILES
from ..core.paths import ProjectPathError, reject_redirects, to_wsl_path
from ..core.router import AgentOSError
from ..studios.image.comfyui import validate_art_content
from ..studios.video.comfy_video import VideoOptions, WanVideoProvider
from ..studios.video.video_assembler import VideoAssemblyError, VideoExport, _verify
from ..studios.video.video_pipeline import (
    EXPORT,
    INPUTS,
    BatchSpec,
    JobSpec,
    MediaProbe,
    Pipeline,
    SceneSpec,
    SpeechWorker,
    ToolsSpec,
    WanClips,
    WanSpec,
    random_seed,
)
from ..studios.video.video_series import (
    MAX_SERIES_ITEMS,
    SeriesResume,
    SeriesReview,
    SeriesWindow,
    VideoSeries,
    window_fields,
)
from ..studios.video.video_worker import (
    SILERO_CIS_FILE,
    SILERO_CIS_VOICE,
    silero_cis_verified,
)
from ..tools.base import ToolError
from ..tools.workspace import Workspace
from .media_common import local_ollama

PROFILE = {"id": "wan-vertical-short", "width": 448, "height": 800, "frames": 33,
           "max_frames": 65, "fps": 24, "steps": 20, "export_width": 1080, "export_height": 1920}
DRAFT_PROFILE = {**PROFILE, "id": "wan-vertical-draft", "width": 320, "height": 576,
                 "frames": 17, "max_frames": 33, "steps": 8}
QUALITY_PROFILE = {**PROFILE, "id": "wan-vertical-quality", "frames": 81, "max_frames": 97, "steps": 26}
PROFILES = (PROFILE, DRAFT_PROFILE, QUALITY_PROFILE)
WAN = {item["id"]: WanSpec(**{key: item[key] for key in ("width", "height", "frames", "fps", "steps")})
       for item in PROFILES}
MAX_FRAMES = {item["id"]: item["max_frames"] for item in PROFILES}
SPEECH = {"en": {"provider": "kokoro", "voice": "af_heart"},
          "ru": {"provider": "silero", "voice": "xenia"}}
PUBLISHING_RU = {"language": "ru", "provider": "silero", "voice": SILERO_CIS_VOICE,
                 "model": "v5_cis_base_nostress", "license": "MIT"}
CYRILLIC = re.compile(r"[А-Яа-яЁё]")
ASR_MODEL = "Systran/faster-whisper-small"
ARTIFACT_LIMIT = 128_000_000
MIN_DISK_BYTES = 1024**3


def mostly_russian(text):
    latin = sum(char.isalpha() and unicodedata.name(char, "").startswith("LATIN ") for char in text)
    return len(CYRILLIC.findall(text)) > latin


class FirstFrame(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: str = Field(min_length=1, max_length=4 * ((MAX_UPLOAD + 2) // 3))
    mime: Literal["image/png", "image/jpeg"]

    def png(self):
        return decode_bitmap(base64.b64decode(self.data, validate=True), self.mime)


class VideoInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    profile: Literal["wan-vertical-short", "wan-vertical-draft", "wan-vertical-quality"]
    prompt: str = Field(min_length=1, max_length=2000)
    speech_language: Literal["ru", "en"] = "en"
    text: str = Field(min_length=1, max_length=4000)
    negative: str = Field(default="", max_length=2000)
    motion: str = Field(default="", max_length=1000)
    first_frame: FirstFrame | None = None
    seed: StrictInt | None = Field(default=None, ge=0, le=2**53 - 1)

    @field_validator("text")
    @classmethod
    def english_voice(cls, value, info: ValidationInfo):
        if info.data.get("speech_language") == "en" and mostly_russian(value):
            raise ValueError("Для af_heart введите английский текст или выберите озвучку «Русский».")
        return value


class VideoStart(VideoInput):
    project_id: str = Field(min_length=1, max_length=80)


class VideoBatch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    project_id: str = Field(min_length=1, max_length=80)
    jobs: list[VideoInput] = Field(min_length=1, max_length=MAX_SERIES_ITEMS)
    window: SeriesWindow | None = None
    submission_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")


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


def speech_metadata(language):
    return {"language": language, **SPEECH[language]}


def current_speech(language):
    if language == "ru":
        return PUBLISHING_RU.copy()
    return speech_metadata(language) | {"model": "v1.0", "license": "Apache-2.0"}


def language_checks(checks, language):
    other = {"kokoro", "silero"} - {SPEECH[language]["provider"]}
    return {key: check for key, check in checks.items() if key not in other | {"i2v"}}


class PanelVideo:
    def __init__(self, worker):
        self.worker = worker
        self.media = worker.media
        self.cfg = worker.router.cfg.video
        self.managed = self.media.managed
        self.staging = Path(self.cfg.staging_root or worker.data_dir / "video-work").expanduser().absolute()
        self.series = VideoSeries(self)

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
        weights = nodes = i2v = None
        weight_message = "Список моделей Wan недоступен. Проверьте подключение к ComfyUI"
        node_message = "Список узлов Wan недоступен. Проверьте подключение к ComfyUI"
        message = "Включите локальный ComfyUI в конфигурации панели"
        if comfy.enabled:
            try:
                caps = self.provider().capabilities(include_graph=True)
                online = caps["online"]
                if online:
                    i2v = caps.get("i2v", False)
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
            "i2v": diagnostic(i2v, "ComfyUI принимает первый кадр",
                              "Для I2V нужен LoadImage и вход start_image в Wan22ImageToVideoLatent"),
        }

    def speech_checks(self):
        code = ("import importlib.util as u,json; "
                "print(json.dumps({n: u.find_spec(n) is not None for n in "
                "('kokoro','faster_whisper','soundfile','numpy','torch','silero_stress','num2words')}))")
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
        cis_model = cache / "silero" / SILERO_CIS_FILE if cache else None
        missing_cis = [name for name in ("torch", "silero_stress", "num2words", "soundfile", "numpy")
                       if not (modules or {}).get(name)]
        silero = not missing_cis and cis_model and silero_cis_verified(cis_model)
        if modules is None:
            silero_message = "Интерпретатор озвучки недоступен."
        elif missing_cis:
            silero_message = "Для ru_ekaterina отсутствуют модули: " + ", ".join(missing_cis)
        elif not cis_model or not cis_model.is_file():
            silero_message = f"Для ru_ekaterina отсутствует video.hf_home/silero/{SILERO_CIS_FILE}"
        else:
            silero_message = f"Контрольная сумма {SILERO_CIS_FILE} не совпала с проверенной MIT-сборкой."
        asr = audio and modules.get("faster_whisper") and cache and cached_model(
            cache, ASR_MODEL, ("model.bin", "config.json", "tokenizer.json"))
        return {
            "worker": diagnostic(modules is not None, "Интерпретатор отвечает",
                                 "Укажите рабочий video.worker_python"),
            "kokoro": diagnostic(None if modules is None else bool(kokoro), "Kokoro и голос af_heart доступны",
                                 "Проверьте Kokoro, зависимости и локальный кэш video.hf_home"),
            "silero": diagnostic(None if modules is None else bool(silero), "Silero CIS · ru_ekaterina (MIT) доступен",
                                 silero_message),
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
                ("libx264", encoders), ("aac", encoders), ("subtitles", filters))),
                "FFmpeg поддерживает H.264, AAC и ASS", "Нужен FFmpeg с libx264, AAC и libass"),
            "ffprobe": diagnostic(command([self.cfg.ffprobe, "-version"]) is not None,
                                  "FFprobe доступен", "FFprobe недоступен"),
            "storage": diagnostic(self.check_storage(project), "Каталоги доступны для записи",
                                  "Проверьте папку проекта и video.staging_root"),
        }

    def enqueue(self, project_id, inputs, batch_id=None, *, series=None):
        project = self.project(project_id)
        checks = self.capabilities(project)
        blockers = dict.fromkeys(
            check["message"] for language in {item.speech_language for item in inputs}
            for check in language_checks(checks, language).values() if check["status"] != "ready"
        )
        if blockers:
            raise HTTPException(503, " · ".join(blockers))
        jobs = []
        for item in inputs:
            reference = None
            options = {"batch_id": batch_id, "windows_path": project["windows_path"],
                       "input": item.model_dump(exclude={"first_frame"}), "speech": current_speech(item.speech_language)}
            if item.seed is None:
                options["input"]["seed"] = random_seed()
            if item.first_frame:
                check = checks.get("i2v", {})
                if check.get("status") != "ready":
                    raise HTTPException(503, check.get("message", "Поддержка первого кадра недоступна"))
                try:
                    validate_art_content(item.prompt + "\n" + item.motion, has_reference=True)
                    reference = item.first_frame.png()
                except PermissionError as error:
                    raise HTTPException(403, str(error)) from error
                except (ValueError, OSError, Image.DecompressionBombError) as error:
                    raise HTTPException(422, "Первый кадр должен быть PNG или JPEG до 2 МБ и 8 мегапикселей") from error
                options["first_frame"] = {"sha256": hashlib.sha256(reference).hexdigest(), "bytes": len(reference)}
            jobs.append((item.prompt, "", options, reference))
        try:
            return self.worker.enqueue_many(project_id, "video", jobs, series=series)
        except ValueError as error:
            raise HTTPException(403, str(error)) from error

    def status(self, task):
        task_id = task["id"]
        progress = self.media.latest(task_id, "video_progress") or {"stage": None, "progress": None}
        error = self.media.latest(task_id, "video_error")
        submitted = self.media.latest(task_id, "comfy_submission") or {}
        with self.worker.store.connection() as db:
            row = db.execute("SELECT options FROM panel_jobs WHERE task_id=?",
                             (task_id,)).fetchone()
        options = json.loads(row[0]) if row else {}
        result = self.result(task)
        reconciliation = self.media.latest(task_id, "video_reconciliation")
        if task["status"] == "interrupted":
            detail = (reconciliation or {}).get("message", "")
            if not detail and progress["stage"] == "wan":
                detail = "Проверьте прежнее задание в истории ComfyUI."
            error = {"code": "interrupted", "message": "Панель остановилась на этом этапе. "
                                                       "Автоматический повтор отключён. " + detail}
        cancellation = self.media.latest(task_id, "comfy_cancel") or {}
        unconfirmed = cancellation.get("mode") in {"pending_only", "unknown"}
        if task["status"] == "cancelled" and progress["stage"] == "wan" and not cancellation:
            unconfirmed = (self.media.latest(task_id, "recovery") or {}).get("status") == "cancelled"
        if task["status"] == "cancelled" and unconfirmed:
            error = {"code": "cancel_unconfirmed", "message": "Отмена в AgentOS завершена. "
                                                             "Выполняющийся Wan мог продолжить работу в ComfyUI."}
        language = options.get("input", {}).get("speech_language", "en")
        profile = options.get("input", {}).get("profile")
        return {**progress, "error": error, "batch_id": options.get("batch_id"),
                "prompt_id": submitted.get("prompt_id"), "result": result,
                "profile": profile, "mode": "i2v" if options.get("first_frame") else "t2v",
                "speech": (result or {}).get("speech") or options.get("speech") or speech_metadata(language),
                "prompt": self.media.latest(task_id, "video_prompt"), "reconciliation": reconciliation}

    def result(self, task):
        return self.media.latest(task["id"], "video_result") if task["status"] == "done" else None

    def artifacts_ready(self, task, result):
        if not result or not {"clip", "video", "voice", "subtitles", "manifest"} <= result["artifacts"].keys():
            return False
        try:
            for artifact in result["artifacts"].values():
                row = self.managed.entry(task["id"], artifact["name"])
                if not row or not row["ready"] or not self.managed.exists(row):
                    return False
        except (OSError, ProjectPathError):
            return False
        return True

    def recover(self):
        with self.worker.store.connection() as db:
            rows = db.execute("""SELECT t.* FROM tasks AS t JOIN video_attempts v ON v.task_id=t.id
                WHERE t.status='interrupted' OR (t.status='failed' AND v.attempt=1)""").fetchall()
        for row in rows:
            try:
                if row["status"] == "interrupted":
                    self.reconcile(dict(row))
                else:
                    self.series.retry_transient(dict(row))
            except (OSError, ToolError, PipelineFailure, ValueError):
                continue

    def reconcile(self, task):
        tid = task["id"]
        previous = self.media.latest(tid, "video_reconciliation")
        result = self.media.latest(tid, "video_result")
        if task["status"] == "interrupted" and self.artifacts_ready(task, result):
            row = self.managed.entry(tid, result["artifacts"]["video"]["name"])
            try:
                with self.managed.open_video(row) as stream:
                    report = MediaProbe(self.cfg.ffprobe).probe(Path(f"/proc/{os.getpid()}/fd/{stream.fileno()}"))
                    _verify(report, result["speech"]["duration_s"], VideoExport(fps=24))
                if self.worker.store.finish_recovered_video(tid):
                    return
            except (OSError, RuntimeError, VideoAssemblyError, KeyError, ValueError):
                pass
        submitted = self.media.latest(tid, "comfy_submission") or {}
        external = "unknown"
        message = "Проверьте историю ComfyUI. Повтор разрешён после подтверждения исхода."
        try:
            identifier = str(uuid.UUID(submitted.get("prompt_id", "")))
        except (ValueError, TypeError, AttributeError):
            identifier = None
        if identifier:
            try:
                with self.provider().transport.client() as client:
                    r = client.get("/history/" + identifier, timeout=3)
                    r.raise_for_status()
                    job = r.json().get(identifier, {})
                    if job.get("status", {}).get("status_str") == "error":
                        external = "failed"
                        message = "История ComfyUI подтверждает ошибку. Можно создать новую попытку."
                    elif job.get("status", {}).get("completed") is True:
                        external = "done"
                        message = "ComfyUI завершил граф. Проверенный экспорт AgentOS отсутствует. Можно создать новую попытку."
                        if job.get("outputs") and self.media.latest(tid, "video_raw") is None:
                            self.media.event(tid, "video_raw", {"prompt_id": identifier})
                    else:
                        q = client.get("/queue", timeout=3)
                        q.raise_for_status()
                        if any(len(row) > 1 and row[1] == identifier for key in ("queue_running", "queue_pending")
                               for row in q.json().get(key, [])):
                            external = "active"
                            message = "Прежнее задание ещё в ComfyUI. После завершения нажмите «Сверить ComfyUI»."
            except (httpx.HTTPError, ValueError, TypeError, AttributeError):
                pass
        elif self.media.latest(tid, "wan_dispatch") is None:
            external = "not_sent"
            message = "Панель остановилась до отправки графа. Можно создать новую попытку."
        state = {"external": external, "message": message}
        if state != previous:
            self.media.event(tid, "video_reconciliation", state)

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
                if name == "asr":
                    self.media.event(task_id, "video_raw", {})

        def emit(name, payload):
            self.media.event(task_id, name, payload)

        try:
            stage("preflight")
            project = self.project(task["project_id"])
            if project["windows_path"] != options["windows_path"] or not self.check_storage(project):
                raise PipelineFailure("storage", "Папка проекта изменилась или недоступна.")
            root = self.staging / task_id
            reject_redirects(root)
            for label, path in (("проекта", self.managed.root(project["windows_path"])), ("временных файлов", self.staging)):
                parent = next(candidate for candidate in (path, *path.parents) if candidate.exists())
                if shutil.disk_usage(parent).free < MIN_DISK_BYTES:
                    raise PipelineFailure("disk_space", f"В каталоге {label} требуется не менее 1 ГиБ свободного места.")
            root.mkdir(mode=0o700, parents=True, exist_ok=False)
            item = VideoInput.model_validate(options["input"])
            reference = self.first_frame(task_id, options)
            stage("prepare")
            prompts = self.prepare_prompt(item, stop)
            emit("video_prompt", prompts)
            scene = SceneSpec(prompt=prompts.get("sent", prompts["wan"]), negative=prompts["wan_negative"],
                              seed=random_seed() if item.seed is None else item.seed)
            language = item.speech_language
            job = JobSpec(id=task_id, text=item.text, scenes=[scene], wan=WAN[item.profile], output="job",
                          language=language, speech_language="ru" if language == "ru" else "a",
                          voice=(options.get("speech") or speech_metadata(language))["voice"],
                          max_motion_frames=MAX_FRAMES[item.profile])
            tools = ToolsSpec(**self.cfg.model_dump(exclude={"staging_root", "prompt_writer_role"}))
            spec = BatchSpec(root=str(root), tools=tools, jobs=[job], asr_model=ASR_MODEL)
            clips = self.clips(root, stop, stage, emit, reference)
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
            result = self.publish(task, options, finished, stage, item, prompts, reference)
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

    def first_frame(self, task_id, options):
        snapshot = options.get("first_frame")
        if not snapshot:
            return None
        try:
            with self.media.workspace(task_id).open_file("reference.png", "rb") as stream:
                image = stream.read(MAX_UPLOAD + 1)
            if not 0 < len(image) <= MAX_UPLOAD or len(image) != snapshot["bytes"] or (
                hashlib.sha256(image).hexdigest() != snapshot["sha256"]
            ):
                raise ValueError("Контрольная сумма не совпала")
            return image
        except (ValueError, OSError, ToolError) as error:
            raise PipelineFailure("first_frame", "Первый кадр задачи отсутствует или изменился.") from error

    def prepare_prompt(self, item, stop):
        router = self.worker.router
        role = self.cfg.prompt_writer_role
        prompts = {"original": item.prompt, "wan": item.prompt,
                   "original_negative": item.negative, "wan_negative": item.negative}
        fields = ["wan", "wan_negative"]
        if item.motion:
            prompts.update(original_motion=item.motion, wan_motion=item.motion)
            fields.append("wan_motion")
        for key in fields:
            text = prompts[key]
            if not mostly_russian(text):
                continue
            if not local_ollama(router) or role not in router.cfg.roles:
                raise PipelineFailure("prepare", "Для русского описания настройте локальную роль video.prompt_writer_role.")
            instruction = (
                "Translate this video prompt into English. Return only the translation. "
                "Preserve every subject, object, color, action, camera direction, framing and style. "
                "Do not add or substitute details. Keep short prompts short."
            )
            if key == "wan_motion":
                instruction = (
                    "Translate the Russian motion instruction literally into English. "
                    "The user message is JSON with motion to translate and scene_context in English. "
                    "Use scene_context as a glossary only for ambiguous words or subject names. "
                    "Translate only motion. Preserve its sentences, all subjects, directions and camera behavior. "
                    "Add no words or details from scene_context. Return only the translation."
                )
                text = json.dumps({"scene_context": prompts["wan"], "motion": text}, ensure_ascii=False)
            with self.worker.gpu.model_work(cancel=stop):
                try:
                    answer = router.chat(role, [
                        {"role": "system", "content": instruction},
                        {"role": "user", "content": text},
                    ], think=False, num_predict=800, keep_alive=0, max_retries=0)
                except AgentOSError as error:
                    name = type(error).__name__
                    raise PipelineFailure("prepare", f"Ollama не подготовила запрос для Wan ({name}).") from error
            translated = answer.content.strip()
            if translated.startswith(('"', '«')) and translated.endswith(('"', '»')):
                translated = translated[1:-1].strip()
            if not 0 < len(translated) <= 2000 or CYRILLIC.search(translated) or re.search(
                r"</?(?:think|analysis)\b", translated, re.IGNORECASE
            ):
                raise PipelineFailure("prepare", "Локальная модель не вернула перевод описания на английский.")
            prompts[key] = translated
            prompts["translator"] = router.cfg.roles[role].model
        if item.motion:
            prompts["sent"] = "\n".join((prompts["wan"], prompts["wan_motion"]))
            if len(prompts["sent"]) > 2000:
                raise PipelineFailure("prepare", "Описание и движение вместе должны занимать не больше 2000 символов.")
        return prompts

    def clips(self, root, stop, stage, emit, reference):
        return WanClips(self.provider(), self.worker.gpu, root / "graphs", cancel=stop,
                        on_wait=lambda _: stage("gpu_wait"), on_event=emit, on_generation=lambda: stage("wan"),
                        reference=reference)

    def publish(self, task, options, finished, stage, item, prompts, reference):
        task_id = task["id"]
        manifest = Path(finished.manifest)
        reject_redirects(manifest.parent)
        workspace = Workspace(manifest.parent, create=False)
        with workspace.open_file(manifest.name) as stream:
            data = json.load(stream)
        clip = data["клипы"][0]
        probe = data["ffprobe"]
        video = next(stream for stream in probe["streams"] if stream["codec_type"] == "video")
        generation = {"profile": item.profile, "width": clip["ширина"], "height": clip["высота"],
                      "frames": clip["кадров"], "fps": clip["fps"], "steps": clip["шагов"],
                      "seed": clip["seed"], "duration_s": float(clip["длительность"])}
        generation["mode"] = "i2v" if reference is not None else "t2v"
        speech = (options.get("speech") or speech_metadata(item.speech_language)) | {
            "duration_s": data["озвучка"]["seconds"]}
        export = {"width": video["width"], "height": video["height"],
                  "fps": PROFILE["fps"], "duration_s": float(probe["format"]["duration"])}
        stage_keys = {"клипы": "wan", "озвучка": "tts", "распознавание": "asr", "сборка": "assembly"}
        timings = {stage_keys[step.name]: round(step.seconds, 3) for step in finished.stages}
        data.update(task_id=task_id, project_id=task["project_id"], batch_id=options["batch_id"],
                    prompt_id=clip["prompt_id"], generation=generation, export=export, timings_s=timings,
                    speech=speech, prompt=prompts)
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
        if reference is not None:
            name = "first-frame.png"
            self.managed.publish(task_id, options["windows_path"], name, reference)
            url = f"/video/tasks/{task_id}/files/{name}?{query}"
            artifacts["first_frame"] = {"name": name, "download_url": url + "&download=true"}
            data["first_frame"] = options["first_frame"] | {"url": url}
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
        return {"generation": generation, "export": export, "artifacts": artifacts,
                "first_frame": data.get("first_frame"),
                "timings_s": timings, "speech": speech, "prompt": prompts}


class PipelineFailure(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def pipeline_failure(stage, error):
    if error.startswith("WanBackendOffline:"):
        return PipelineFailure("wan_unreachable", "ComfyUI не ответил до отправки графа.")
    if error.startswith("WanReferenceError:"):
        return PipelineFailure("wan_i2v_input", error.partition(": ")[2])
    if error.startswith("VoiceTooLong:"):
        return PipelineFailure("voice_too_long", error.partition(": ")[2])
    if stage == "wan" and re.search(r"out of memory|outofmemory|cuda oom", error, re.IGNORECASE):
        return PipelineFailure("wan_oom", "ComfyUI: не хватило видеопамяти для Wan. Выберите быстрый профиль.")
    if stage == "wan" and (node := re.search(r"ComfyUI: ошибка узла ([A-Za-z0-9_]{1,60})$", error)):
        return PipelineFailure("wan_node", f"ComfyUI: сбой в узле {node[1]}. Подробности в истории задания.")
    if error.startswith("WanSubmissionUnknown:"):
        return PipelineFailure("wan_submission_unknown", "ComfyUI мог принять граф. Повторный POST не отправлен.")
    if error.startswith("TimeoutError:"):
        return PipelineFailure("timeout", "Истёк лимит выполнения этапа.")
    messages = {
        "gpu_wait": "Не удалось дождаться блокировки GPU.",
        "wan": "Не удалось получить проверенный клип. Проверьте историю ComfyUI и FFprobe.",
        "tts": "Не удалось получить WAV. Проверьте выбранный TTS, локальный кэш и процесс озвучки.",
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
        ".srt": "application/x-subrip", ".json": "application/json", ".png": "image/png",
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


async def video_body(request, schema, jobs):
    limit = jobs * (4 * ((MAX_UPLOAD + 2) // 3)) + 65_536
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise HTTPException(413, "Запрос превышает лимит загрузки первых кадров")
        body.extend(chunk)
    try:
        return schema.model_validate_json(body)
    except ValidationError as error:
        raise HTTPException(422, error.errors(include_url=False, include_context=False, include_input=False)) from error


def video_routes(worker, authorize):
    routes = APIRouter(prefix="/video", dependencies=[Depends(authorize)])
    video = worker.video

    @routes.get("/capabilities")
    def capabilities(project_id: str):
        checks = video.capabilities(video.project(project_id))
        speech = {
            language: current_speech(language) | {"ready": all(
                check["status"] == "ready" for check in language_checks(checks, language).values())}
            for language in SPEECH
        }
        return {"ready": speech["en"]["ready"], "speech": speech, "i2v": checks.get("i2v"),
                "max_batch": MAX_SERIES_ITEMS, "profiles": PROFILES, "checks": checks}

    @routes.post("/tasks", status_code=201)
    async def enqueue(request: Request):
        value = await video_body(request, VideoStart, 1)
        item = VideoInput.model_validate(value.model_dump(exclude={"project_id"}))
        ids = await run_in_threadpool(video.enqueue, value.project_id, [item])
        return {"id": ids[0]}

    @routes.post("/batches", status_code=201)
    async def enqueue_batch(request: Request):
        value = await video_body(request, VideoBatch, MAX_SERIES_ITEMS)
        batch_id = value.submission_id or uuid.uuid4().hex
        now = datetime.now(UTC)
        digest = hashlib.sha256(value.model_dump_json(exclude={"submission_id"}).encode()).hexdigest()
        series = {"id": batch_id, "project_id": value.project_id, "created": now.isoformat(), "fingerprint": digest}
        with worker.store.connection() as db:
            ids = video.series.existing(db, series)
        if ids is None:
            start, cutoff, zone = window_fields(value.window, now)
            series.update(start_at=start, cutoff_at=cutoff, zone=zone)
            ids = await run_in_threadpool(video.enqueue, value.project_id, value.jobs, batch_id, series=series)
        return {"batch_id": batch_id, "ids": ids}

    @routes.get("/batches")
    def batches(project_id: str):
        return {"items": video.series.list(project_id)}

    @routes.get("/batches/{batch_id}")
    def batch(batch_id: str, project_id: str):
        return video.series.summary(batch_id, project_id)

    @routes.post("/batches/{batch_id}/resume")
    def resume(batch_id: str, project_id: str, value: SeriesResume):
        return video.series.resume(batch_id, project_id, value)

    @routes.post("/batches/{batch_id}/cancel")
    def cancel_batch(batch_id: str, project_id: str):
        return video.series.cancel(batch_id, project_id)

    @routes.post("/batches/{batch_id}/items/{task_id}/review")
    def review(batch_id: str, task_id: str, project_id: str, value: SeriesReview):
        return video.series.review(batch_id, project_id, task_id, value)

    @routes.get("/batches/{batch_id}/decisions.csv")
    def decisions_csv(batch_id: str, project_id: str):
        rows = video.series.decisions(batch_id, project_id)
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["item", "attempt", "task_id", "status", "language", "review", "reviewed_at", "request"])
        for row in rows:
            writer.writerow([row["item"], row["attempt"], row["task_id"], row["status"],
                              row["language"], row["review"], row["reviewed_at"], row["request"]])
        return Response(
            buffer.getvalue(), media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="video-decisions-{batch_id}.csv"'},
        )

    @routes.post("/batches/{batch_id}/items/{task_id}/{operation}")
    def attempt(batch_id: str, task_id: str, project_id: str, operation: Literal["rerun", "reconcile"]):
        video.project(project_id)
        if not video.series.contains(batch_id, project_id, task_id):
            raise HTTPException(404, "Попытка не найдена.")
        task = worker.store.task(task_id)
        if operation == "rerun":
            video.series.rerun(task)
        elif task["status"] in {"interrupted", "failed", "cancelled"}:
            video.reconcile(task)
        return video.series.summary(batch_id, project_id)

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
