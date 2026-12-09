"""Общее для Image Studio и 3D Studio: схемы, хранилище медиа, маршруты /media/*.

Здесь лежит то, что нужно обеим студиям: pydantic-схемы запросов, проверки
окружения, базовый класс `MediaCommon` с общими методами (очередь результатов,
журнал событий, публикация в папку проекта, диспетчер `run`) и маршруты выдачи
файлов. Методы самих студий подмешиваются миксинами из `routes_image.py` и
`routes_scene.py`, объект собирается в `panel_media.py`.
"""

import base64
import hashlib
import json
import os
import subprocess
from contextlib import nullcontext
from typing import Literal
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from PIL import Image
from pydantic import BaseModel, Field, StrictBool, StrictInt

from ..core import stacks as stack_registry
from ..core.bitmaps import MAX_UPLOAD, decode_bitmap
from ..core.image_trash import ImageTrash
from ..core.managed_media import ManagedMedia
from ..core.paths import ProjectPathError
from ..core.router import AgentOSError
from ..studios.image.art_review import (
    ArtReviewUnavailable,
)
from ..studios.image.comfyui import (
    MAX_RESULT,
    ComfyUIProvider,
    ImageModeError,
    validate_mature_mode,
)
from ..studios.scene.model_versions import details as scene_version
from ..studios.scene.neural_config import ProviderId
from ..studios.scene.scene_diagnostics import (
    scene_failure,
)
from ..studios.scene.scene_source import SCAD_NAME, source_files
from ..studios.scene.scene_studio import (
    owner_quality,
)
from ..tools.base import ToolError
from ..tools.workspace import Workspace

SCENE_IMAGE = stack_registry.get("3d").image
EXPORT_LIMIT = 32_000_000
ARTIFACT_TYPES = {
    "preview.png": "image/png", "image.png": "image/png", "model.stl": "application/octet-stream",
    "model.glb": "model/gltf-binary", "model.blend": "application/octet-stream",
    "model.fbx": "application/octet-stream", "back.png": "image/png",
    "left.png": "image/png", "face.png": "image/png", "hands.png": "image/png",
    "game.glb": "model/gltf-binary", "game.fbx": "application/octet-stream",
    "detail-upper.png": "image/png", "detail-lower.png": "image/png",
    "lod1.glb": "model/gltf-binary", "lod2.glb": "model/gltf-binary",
    "lod1.fbx": "application/octet-stream", "lod2.fbx": "application/octet-stream",
    "front.png": "image/png", "side.png": "image/png", "pose.png": "image/png", "scene-reference.png": "image/png",
    "scene-report.json": "application/json",
    "scene-manifest.json": "application/json",
    "print-report.json": "application/json", "model.3mf": "application/octet-stream",
    SCAD_NAME: "application/octet-stream",
}
# T19.10: параметры, которые подставляются из истории (seed — нет: история даёт новый кадр).
HISTORY_FIELDS = ("checkpoint", "workflow", "negative_prompt", "width", "height", "steps", "sampler", "cfg", "preset")
EXPORT_FIELDS = (*HISTORY_FIELDS, "seed")


class MediaSaveError(RuntimeError):
    """Результат уже получен, запись в папку можно повторить."""


class MediaInput(BaseModel):
    project_id: str | None = None
    chat_id: str | None = None
    prompt: str = Field(min_length=1, max_length=4000)
    reference: str | None = None
    mime: str = ""


class SceneInput(MediaInput):
    backend: Literal["openscad", "blender", "auto"] = "openscad"
    asset: Literal["character", "prop"] | None = None
    character_engine: Literal["kit", "legacy"] | None = None
    prop_engine: Literal["catalog", "legacy"] | None = None
    asset_style: Literal["low", "mid"] | None = None
    body_base: Literal["own", "makehuman"] | None = None
    variants: StrictInt = Field(default=1, ge=1, le=4)
    general: bool = False
    prop_preset: Literal["unity", "unreal", "godot"] = "godot"
    revision_of: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    edit_character: bool = False
    features: list[str] = Field(default_factory=list, max_length=25)
    dimensions_mm: tuple[float, float, float] | None = None
    # T19.11: требования к отверстиям и стенкам; проверяются по сетке в контейнере.
    hole_count: int | None = Field(default=None, ge=0, le=200)
    hole_diameter_mm: float | None = Field(default=None, gt=0, le=100_000)
    hole_tolerance_mm: float | None = Field(default=None, ge=0, le=1000)
    hole_diameters_mm: list[float] = Field(default_factory=list, max_length=50)
    min_wall_mm: float | None = Field(default=None, gt=0, le=1000)


class ForgeRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    prompt: str = Field(min_length=2, max_length=160)
    slot: Literal["head", "back", "hand"]


class ForgeApproval(BaseModel):
    project_id: str
    confirmed: StrictBool


class NeuralSceneInput(MediaInput):
    provider: ProviderId = "step1x-3d"
    variants: StrictInt = Field(default=3, ge=1, le=4)
    rig: bool = True


class RatingCriteria(BaseModel):
    face: StrictInt = Field(ge=1, le=5)
    hands: StrictInt = Field(ge=1, le=5)
    proportions: StrictInt = Field(ge=1, le=5)
    clothing: StrictInt = Field(ge=1, le=5)
    pose: StrictInt = Field(ge=1, le=5)


class SceneRating(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    rating: StrictInt = Field(ge=1, le=5)
    criteria: RatingCriteria | None = None


class ImageInput(MediaInput):
    prompt: str = Field(default="", max_length=4000)
    provider: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=4000)
    confirmed: bool = False
    options: dict = Field(default_factory=dict)
    # Устарело (S17, снято в G.4): проектное согласие не требуется, поле не учитывается.
    adult_fictional: bool = False
    mature_mode: bool | None = None
    # Серия из N кадров (1–8): seed кадра i = seed первого кадра + i.
    series: int = Field(default=1, ge=1, le=8)


class ComposeImageInput(BaseModel):
    mature_mode: bool | None = None
    project_id: str | None = None
    description: str = Field(min_length=1, max_length=4000)
    checkpoint: str = Field(min_length=1, max_length=300)
    negative_prompt: str = Field(default="", max_length=4000)
    preset: str | None = Field(default=None, max_length=60)


class SaveImage(BaseModel):
    filename: str = Field(pattern=r"^[\w][\w .-]{0,90}\.(?:png|stl)$")
    artifact: Literal["image.png", "model.stl"] = "image.png"


def local_ollama(router) -> bool:
    endpoint = urlsplit(router.cfg.ollama.base_url)
    return endpoint.scheme in {"http", "https"} and endpoint.hostname in {"localhost", "127.0.0.1", "::1"}


def installed_roles(router, *, timeout=2) -> dict[str, bool]:
    if not local_ollama(router):
        return dict.fromkeys(router.cfg.roles, False)
    with httpx.Client(trust_env=False) as client:
        response = client.get(router.cfg.ollama.base_url.rstrip("/") + "/api/tags", timeout=timeout)
        response.raise_for_status()
        inventory = response.json()["models"]
    if not isinstance(inventory, list) or any(not isinstance(item["name"], str) for item in inventory):
        raise ValueError("Некорректный список моделей")
    models = {item["name"] for item in inventory}
    return {role: spec.model in models or f"{spec.model}:latest" in models
            for role, spec in router.cfg.roles.items()}


def docker_image_available(image) -> bool:
    try:
        return subprocess.run(["docker", "image", "inspect", image], timeout=4,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def scene_image_available() -> bool:
    return docker_image_available(SCENE_IMAGE)


async def media_input(request, schema):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > (MAX_UPLOAD * 4 // 3 + 65_536):
            raise HTTPException(413, "Запрос превышает лимит загрузки")
        body.extend(chunk)
    try:
        value = schema.model_validate_json(body)
        incoming = (base64.b64decode(value.reference, validate=True)
                    if value.reference is not None else None)
        if incoming is not None and len(incoming) > MAX_UPLOAD:
            raise HTTPException(413, "Изображение превышает 2 МБ")
        reference = decode_bitmap(incoming, value.mime) if incoming is not None else None
    except (ValueError, OSError, Image.DecompressionBombError) as error:
        raise HTTPException(422, "Проверьте поля и референс PNG/JPEG до 2 МБ") from error
    return value, reference



class MediaCommon:
    """Общая часть PanelMedia. Методы студий дают миксины ImageMedia и SceneMedia."""

    def __init__(self, worker, providers=None):
        self.worker = worker
        self.providers = dict(providers or {})
        self.managed = ManagedMedia(worker.projects)
        self.trash = ImageTrash(worker.store, worker.data_dir, managed=self.managed)

    def workspace(self, task_id):
        return Workspace(self.worker.data_dir / "runs" / task_id / "media")

    def unload_ollama(self) -> list[str] | str:
        """Выгрузить модели Ollama перед кадром; недоступная Ollama не мешает генерации."""
        try:
            return self.worker.gpu.unload_ollama()
        except (httpx.HTTPError, ValueError) as error:
            return f"не выгружено: {type(error).__name__}"

    @property
    def result_limit(self) -> int:
        """Лимит готового PNG из comfyui.max_result_mb; референсы ограничены MAX_UPLOAD (2 МБ)."""
        cfg = getattr(self.worker.router.cfg, "comfyui", None)
        return getattr(cfg, "max_result_mb", MAX_RESULT // 1_000_000) * 1_000_000

    def project(self, project_id):
        if project_id is None:
            return None
        project = self.worker.projects.show(project_id)
        if project["archived"]:
            raise PermissionError("Архивный проект недоступен")
        return project

    def requeue_results(self):
        """Возобновить только выдачу с известным результатом или prompt_id."""
        with self.worker.store.connection() as db:
            rows = db.execute("""SELECT t.id FROM tasks t JOIN panel_jobs j ON j.task_id=t.id
                WHERE t.status='interrupted' AND t.archived=0 AND t.kind IN ('image','scene')
                AND NOT EXISTS (SELECT 1 FROM image_trash WHERE task_id=t.id)
                AND NOT EXISTS (SELECT 1 FROM events WHERE task_id=t.id AND component='state'
                                AND json_extract(payload,'$.status')='cancel_requested')
                AND (EXISTS (SELECT 1 FROM events WHERE task_id=t.id AND component='media_result'
                             AND json_extract(payload,'$.status') IN ('done','geometry_only'))
                     OR (json_extract(j.options,'$.provider')='comfyui'
                         AND EXISTS (SELECT 1 FROM events WHERE task_id=t.id AND component='comfy_submission')
                         AND NOT EXISTS (SELECT 1 FROM events WHERE task_id=t.id AND component='comfy_cancel')))""").fetchall()
        for row in rows:
            self.worker.store.transition(row["id"], "queued", expected={"interrupted"})

    def finish_result(self, task, job, result, stage, *, recover=False):
        if result["status"] not in {"done", "geometry_only"}:
            return "failed"
        target = job.get("windows_path")
        if recover and not target and task["project_id"]:
            target = self.project(task["project_id"])["windows_path"]
        if target:
            stage("save_result")
            self.publish(task, result, target)
        elif not all(self.workspace(task["id"]).resolve(name).is_file() for name in result["files"] if name in ARTIFACT_TYPES):
            raise MediaSaveError("Сохранённый файл задачи недоступен.")
        return "done"

    def run(self, task, job, cancel):
        task_id = task["id"]

        def stage(name, attempt=None):
            if self.worker.stop_event.is_set() or cancel.is_set():
                raise InterruptedError("Запрошена остановка")
            self.event(task_id, "stage", {"stage": name, "attempt": attempt})

        result = self.result(task_id)
        if result and result["status"] in {"done", "geometry_only"}:
            return self.finish_result(task, job, result, stage, recover=True)
        submission = self.latest(task_id, "comfy_submission") if job.get("provider") == "comfyui" else None
        if submission:
            stage("generate")
            adapter = self.providers.get("comfyui")
            if not isinstance(adapter, ComfyUIProvider):
                raise LookupError("ComfyUI недоступен для получения готового кадра")
            generated, mime = adapter.resume_job(
                submission["prompt_id"], cancel, self.worker.stop_event,
                lambda component, payload: self.event(task_id, component, payload))
            stage("prepare_result")
            result = self.image_frame(task_id, job, generated, mime)
            self.event(task_id, "media_result", result)
            return self.finish_result(task, job, result, stage, recover=True)

        artifacts = self.workspace(task_id)
        reference = None
        if job.get("has_reference"):
            with artifacts.open_file("reference.png", "rb") as stream:
                reference = stream.read(MAX_UPLOAD)
        project = self.project(task["project_id"])
        if task["kind"] == "image":
            adapter = self.image_provider({**job, "prompt": task["request"]}, project, reference)
            if adapter.external and adapter.destination != job.get("destination"):
                raise PermissionError("Адрес провайдера изменился. Нужно новое согласие.")
            description = job.get("description", "")
            review_text = "\n".join(dict.fromkeys(filter(None, (description, task["request"]))))
            stage("review")
            self.check_art(review_text, task["project_id"], adapter, reference is not None)
            mode = job.get("mature_mode")
            if job.get("mode_snapshot") and not isinstance(mode, bool):
                raise ImageModeError("Не сохранилось значение режима 18+ у задания. Отправьте запрос заново.")
            validate_mature_mode(review_text, mode)
            if isinstance(adapter, ComfyUIProvider):
                self.require_clip_language(task["request"], job.get("options", {}).get("negative_prompt", ""))
            try:
                def wait(reason):
                    self.event(task_id, "stage", {"stage": "gpu_wait", "reason": reason})

                warning = self.review_art(review_text, cancel, on_wait=wait)
            except ArtReviewUnavailable as error:
                self.event(task_id, "art_review", {"unavailable": str(error)})
                raise
            except PermissionError as error:
                self.event(task_id, "art_review", {"blocked": str(error)})
                raise
            if warning:
                self.event(task_id, "art_review", {"warning": warning})
            local = not adapter.external
            # Локальный генератор занимает видеопамять: ждём задачи с моделью Ollama и выгружаем её модели.
            gpu = (self.worker.gpu.image_work(
                on_wait=lambda reason: self.event(task_id, "stage", {"stage": "gpu_wait", "reason": reason}),
                cancel=cancel) if local else nullcontext())
            with gpu:
                if local:
                    self.event(task_id, "gpu_prepare", {"ollama_unloaded": self.unload_ollama()})
                stage("generate")
                action = self.worker.store.begin_action(task_id, {"stage": "image_generate", "provider": job["provider"]})
                if adapter.external:
                    self.event(task_id, "image_transfer", {
                        "provider": job["provider"], "prompt_sha256": hashlib.sha256(task["request"].encode()).hexdigest(),
                        "has_reference": reference is not None,
                    })
                try:
                    # Повторная проверка при выполнении: содержание могло измениться между постановкой и запуском.
                    self.check_art(review_text, task["project_id"], adapter, reference is not None)
                    if hasattr(adapter, "generate_job"):
                        generated, mime = adapter.generate_job(
                            task["request"], reference, job.get("options", {}), cancel, self.worker.stop_event,
                            lambda component, payload: self.event(task_id, component, payload))
                    else:
                        generated, mime = adapter.generate(task["request"], reference,
                                                           os.getenv(adapter.key_env) if adapter.key_env else None)
                finally:
                    if local and hasattr(adapter, "free") and not self.worker.stop_event.is_set():
                        self.event(task_id, "gpu_release", {"comfyui_freed": adapter.free()})
                self.worker.store.finish_action(action, {"ok": True})
            stage("prepare_result")
            result = self.image_frame(task_id, job, generated, mime)
        else:
            try:
                self.prepare_version(task, job, artifacts, stage, cancel)
                result = self.scene(task, job, reference, artifacts, stage, cancel)
            except InterruptedError:
                raise
            except (AgentOSError, ToolError, ValueError, OSError, RuntimeError, httpx.HTTPError) as error:
                latest = self.latest(task_id, "stage") or {}
                safe_detail = getattr(error, "detail", "")
                failure = scene_failure(latest.get("stage"), latest.get("attempt"), type(error).__name__)
                if safe_detail:
                    failure["reason"] += " " + safe_detail + "."
                if (job.get("asset") or job.get("product_source") or job.get("neural_provider")) and isinstance(error, ToolError):
                    failure["reason"] = str(error)
                self.event(task_id, "error", {"type": type(error).__name__})
                result = {"status": "failed", "backend": job["backend"], "files": [],
                          "feedback": failure["reason"], "failure": failure}
            if "template" in job:
                result["template"] = job["template"]
            if (task["project_id"] and result["status"] in {"done", "geometry_only"}
                    and "scene-report.json" not in result["files"]):
                with artifacts.open_file("scene-report.json", "w") as stream:
                    json.dump({"prompt":task["request"], "engine":job["backend"], "result":result}, stream,
                              ensure_ascii=False)
                result["files"].append("scene-report.json")
        self.event(task_id, "media_result", result)
        return self.finish_result(task, job, result, stage)

    def event(self, task_id, component, payload):
        with self.worker.store.connection() as db:
            self.worker.store._event(db, task_id, component, payload)

    def sale_restriction(self, task_id):
        result = self.result(task_id) or {}
        asset = result.get("asset") or {}
        if any(item.get("commercial_ok") is False or item.get("profile") == "personal"
               for item in (result, asset)):
            reasons = result.get("license_reasons") or asset.get("license_reasons") or []
            return "Только личное использование. Продажа запрещена." + (" " + " ".join(reasons) if reasons else "")
        if (result.get("route") or {}).get("mode") == "neural" and result.get("commercial_ok") is not True:
            return "Коммерческий допуск этой нейро-версии не подтверждён."
        return None

    def result(self, task_id):
        return self.latest(task_id, "media_result")

    def latest(self, task_id, component):
        with self.worker.store.connection() as db:
            row = db.execute("SELECT payload FROM events WHERE task_id=? AND component=? "
                             "ORDER BY sequence DESC LIMIT 1", (task_id, component)).fetchone()
        return json.loads(row["payload"]) if row else None

    def publish(self, task, result, windows_path):
        try:
            paths = {}
            with self.worker.store.connection() as db:
                version = scene_version(db, task["id"])
            scene_folder = f'3d/{version["folder"]}/v{version["version"]}' if version and version["folder"] else None
            storage = {"scene_folder":scene_folder} if scene_folder else {}
            for name in result.get("files", ()):
                if name not in ARTIFACT_TYPES or (task["kind"] == "image") != (name == "image.png"):
                    continue
                if name == SCAD_NAME:
                    if result.get("backend") != "openscad" or not result.get("source_sha256"):
                        raise ValueError("Исходник не соответствует результату OpenSCAD")
                    data = source_files(self.worker.data_dir / "runs" / task["id"] / "media").read(name)
                    if not data:
                        paths[name] = self.managed.registered_path(task["id"], windows_path, name)
                        continue
                    if hashlib.sha256(data).hexdigest() != result["source_sha256"]:
                        raise ValueError("Исходник не соответствует результату OpenSCAD")
                    paths[name] = self.managed.publish(task["id"], windows_path, name, data, **storage)
                    continue
                try:
                    with self.workspace(task["id"]).open_file(name, "rb") as stream:
                        data = stream.read(EXPORT_LIMIT + 1)
                except (FileNotFoundError, ToolError) as error:
                    if isinstance(error, ToolError) and not isinstance(error.__cause__, FileNotFoundError):
                        raise
                    paths[name] = self.managed.registered_path(task["id"], windows_path, name)
                    continue
                if len(data) > EXPORT_LIMIT:
                    raise ValueError("Превышен лимит результата")
                paths[name] = self.managed.publish(task["id"], windows_path, name, data, **storage)
            if not paths:
                raise ValueError("Нет файлов результата для записи")
            self.event(task["id"], "media_save", {"paths": paths})
            return paths
        except (OSError, ToolError, ProjectPathError, ValueError) as error:
            detail = "Не удалось записать результат в папку Windows. Проверьте диск и права, затем повторите сохранение."
            self.event(task["id"], "media_save", {"error": detail})
            raise MediaSaveError(detail) from error

    def read_artifact(self, task_id, name, limit):
        entry = self.managed.entry(task_id, name)
        if entry and entry["ready"]:
            return self.managed.read(entry, limit)
        with self.workspace(task_id).open_file(name, "rb") as stream:
            return stream.read(limit + 1)

    def artifact(self, task_id, name):
        if name not in ARTIFACT_TYPES:
            raise KeyError(name)
        task = self.worker.store.task(task_id)
        result = self.image_result(task_id) if name == "image.png" else self.result(task_id)
        if task["status"] not in {"done", "failed"} or not result or name not in result["files"]:
            raise KeyError(name)
        if result.get("asset") and task["status"] != "done":
            raise KeyError(name)
        return task

def route_helpers(worker):
    """project и enqueue: нужны всем трём группам маршрутов."""
    media = worker.media

    def project(identifier):
        try:
            return media.project(identifier)
        except KeyError as error:
            raise HTTPException(404, "Проект не найден") from error
        except PermissionError as error:
            raise HTTPException(403, str(error)) from error

    def enqueue(kind, value, reference, *, windows_path=None):
        options = value.model_dump(exclude={"prompt", "project_id", "reference", "mime"})
        if windows_path:
            options["windows_path"] = windows_path
        return {"id": worker.enqueue(value.prompt, "", value.project_id, kind, options, reference)}

    return project, enqueue


def common_routes(worker, authorize):
    """Выдача файлов задачи, параметры кадра, экспорт PNG и публикация в проект."""
    routes = APIRouter(dependencies=[Depends(authorize)])
    media = worker.media
    project, _ = route_helpers(worker)

    @routes.get("/media/{task_id}/parameters.json")
    def frame_parameters(task_id: str):
        try:
            parameters = media.export_parameters(task_id)
        except KeyError as error:
            raise HTTPException(404, "Кадр недоступен") from error
        return Response(json.dumps(parameters, ensure_ascii=False, indent=2), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="image-{parameters.get("seed", task_id[:8])}.json"',
                                 "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    @routes.get("/media/{task_id}/export.png")
    def export_frame(task_id: str):
        """Кадр с параметрами внутри PNG: parameters (формат A1111) и agentos (JSON). Пиксели не меняются."""
        from ..core.png_meta import a1111_text, with_text

        try:
            parameters = media.export_parameters(task_id)
            content = media.read_artifact(task_id, "image.png", media.result_limit)
        except (KeyError, OSError, ToolError, ProjectPathError) as error:
            raise HTTPException(404, "Кадр недоступен") from error
        if len(content) > media.result_limit:
            raise HTTPException(413, "Файл результата превышает лимит")
        try:
            content = with_text(content, {"parameters": a1111_text(parameters),
                                          "agentos": json.dumps(parameters, ensure_ascii=False)})
        except ValueError as error:
            raise HTTPException(422, f"PNG не удалось дополнить: {error}") from error
        return Response(content, media_type="image/png", headers={
            "Content-Disposition": f'attachment; filename="image-{parameters.get("seed", task_id[:8])}.png"',
            "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    @routes.get("/media/{task_id}/{name}")
    def download(task_id: str, name: str, project_id: str | None = None,
                 purpose: Literal["personal", "sale"] = "personal"):
        try:
            if name == SCAD_NAME:
                task = worker.store.task(task_id)
                content = (media.read_scad(task, media.result(task_id))
                           if task["project_id"] == project_id and not task["archived"] else None)
                if not content:
                    raise KeyError(name)
            else:
                task = media.artifact(task_id, name)
                if task["kind"] == "scene" and (task["project_id"] != project_id or task["archived"]):
                    raise KeyError(name)
                if task["kind"] == "scene" and purpose == "sale" and (reason := media.sale_restriction(task_id)):
                    raise HTTPException(403, reason)
                content = media.read_artifact(task_id, name, EXPORT_LIMIT)
                if task["kind"] == "scene" and name == "scene-report.json":
                    with worker.store.connection() as db:
                        rated = owner_quality(db, task_id)
                    if rated:
                        content = json.dumps({**json.loads(content), "quality": rated}, ensure_ascii=False).encode()
        except (KeyError, OSError, ToolError, ProjectPathError) as error:
            raise HTTPException(404, "Файл результата недоступен") from error
        if task["kind"] == "scene" and purpose == "sale" and (reason := media.sale_restriction(task_id)):
            raise HTTPException(403, reason)
        if len(content) > EXPORT_LIMIT:
            raise HTTPException(413, "Файл результата превышает лимит")
        return Response(content, media_type=ARTIFACT_TYPES[name], headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
        })

    @routes.post("/media/{task_id}/publish")
    def publish_result(task_id: str, purpose: Literal["personal", "sale"] = "personal"):
        try:
            task = worker.store.task(task_id)
            result = media.result(task_id)
            target = project(task["project_id"])
            if task["kind"] == "scene" and purpose == "sale" and (reason := media.sale_restriction(task_id)):
                raise HTTPException(403, reason)
            saving = media.latest(task_id, "media_save") or {}
            if (not target or not result or result["status"] not in {"done", "geometry_only"}
                    or not result.get("files") or task["status"] not in {"done", "failed", "interrupted"}):
                raise ValueError("Нет готового результата для записи в Windows")
            if task["kind"] == "image" and media.trash.contains(task_id):
                raise ValueError("Кадр удалён или недоступен")
            with worker.store.connection() as db:
                job = db.execute("SELECT options FROM panel_jobs WHERE task_id=?", (task_id,)).fetchone()
            snapshot = json.loads(job["options"]).get("windows_path") if job else None
            paths = media.publish(task, result, snapshot or target["windows_path"])
            if saving.get("error") or task["status"] == "interrupted":
                with worker.store.connection() as db:
                    db.execute("BEGIN IMMEDIATE")
                    if db.execute("UPDATE tasks SET status='done' WHERE id=? AND status IN ('failed','interrupted')",
                                  (task_id,)).rowcount:
                        worker.store._event(db, task_id, "state", {"status": "done"})
            return {"paths": paths}
        except KeyError as error:
            raise HTTPException(404, "Задача не найдена") from error
        except (ValueError, MediaSaveError) as error:
            raise HTTPException(409, str(error)) from error

    return routes
