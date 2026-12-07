"""Локальная очередь 3D и изображений, экспорт и галерея."""

import base64
import hashlib
import json
import os
import re
import subprocess
import uuid
from contextlib import nullcontext, suppress
from io import BytesIO
from typing import Literal
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from PIL import Image
from pydantic import BaseModel, Field, StrictBool, StrictInt, ValidationError

from ..core import stacks as stack_registry
from ..core.bitmaps import MAX_UPLOAD, decode_bitmap
from ..core.image_trash import ImageTrash
from ..core.managed_media import ManagedMedia
from ..core.paths import ProjectPathError
from ..core.privacy import scan
from ..core.router import AgentOSError, ModelNotInstalled, Router
from ..studios.image.art_review import (
    OFFLINE_WARNING,
    ArtReviewDenied,
    ArtReviewUnavailable,
    review,
)
from ..studios.image.comfyui import (
    CYRILLIC,
    MAX_RESULT,
    ComfyUIProvider,
    ImageModeError,
    apply_preset,
    chosen_preset,
    find_preset,
    prompt_with_prefix,
    validate_art_content,
    validate_mature_mode,
)
from ..studios.image.image_providers import provider_ready, require_provider
from ..studios.scene.cc0_body import cc0_available
from ..studios.scene.character_kit import KIT_FILES, edit_sheet, prepare_kit, render_kit
from ..studios.scene.kit_review import rank_kit, review_kit
from ..studios.scene.licenses import load_registry, violation
from ..studios.scene.model_versions import assign as assign_scene_version
from ..studios.scene.model_versions import details as scene_version
from ..studios.scene.model_versions import proposal as scene_name
from ..studios.scene.neural_3d import NEURAL_PROVIDERS, NeuralRequest
from ..studios.scene.neural_config import ProviderId
from ..studios.scene.neural_rank import neural_score
from ..studios.scene.part_forge import approve, audit_timestamp, generate_candidate
from ..studios.scene.photo_scene import describe_photo
from ..studios.scene.print_scene import inspect_print
from ..studios.scene.print_templates import PRINT_DESIGNS
from ..studios.scene.prop_scene import PROP_FILES, prepare_prop, render_prop
from ..studios.scene.scene_asset import (
    ASSET_FILES,
    build_asset_spec,
    quality_state,
    render_asset,
    report_with_quality,
    scene_route,
)
from ..studios.scene.scene_coverage import requested_features
from ..studios.scene.scene_diagnostics import (
    archived_model_failure,
    recorded_blender_failure,
    recorded_openscad_failure,
    scene_failure,
)
from ..studios.scene.scene_pipeline import (
    SceneRequirements,
    build_scene,
    hole_feedback,
    review_image,
    unavailable_checks,
)
from ..studios.scene.scene_source import SCAD_NAME, legacy_scad, source_files
from ..studios.scene.scene_studio import (
    ProductRequest,
    candidate,
    candidate_jobs,
    owner_quality,
    prepare_product,
    variant_rows,
    vary_legacy,
)
from ..studios.scene.scene_templates import (
    PLATE_ID,
    TEMPLATE_VERSION,
    VERSIONS,
    TemplateChanges,
    TemplateStart,
    catalog,
    plate_from_dimensions,
    render_organizer,
    supported,
    template_record,
)
from ..studios.scene.scene_tools import ASSET_IMAGE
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


class PanelMedia:
    def __init__(self, worker, providers=None):
        self.worker = worker
        self.providers = dict(providers or {})
        self.managed = ManagedMedia(worker.projects)
        self.trash = ImageTrash(worker.store, worker.data_dir, managed=self.managed)

    def workspace(self, task_id):
        return Workspace(self.worker.data_dir / "runs" / task_id / "media")

    def check_art(self, prompt: str, project_id: str | None, adapter, has_reference: bool) -> None:
        """Проверить содержание запроса и записать попытку генерации в журнал проекта.

        G.4: проектное согласие больше не требуется (решение владельца) —
        только обе жёсткие блокировки в validate_art_content остаются
        fail-closed. Каждая попытка генерации пишется в журнал (хеш запроса,
        не текст), независимо от исхода проверки.
        """
        with self.worker.store.connection() as db:
            db.execute(
                "INSERT INTO project_audit(project_id,timestamp,action,details) VALUES(?,?,?,?)",
                (project_id or "unassigned", self.worker.store.now(), "art_generation_requested",
                 json.dumps({"prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                            "has_reference": has_reference})))
        validate_art_content(prompt, has_reference=has_reference)

    def review_art(self, prompt, cancel=None, on_wait=None):
        router = self.worker.router
        if not isinstance(router, Router) or not local_ollama(router) or "small" not in router.cfg.roles:
            return OFFLINE_WARNING
        with self.worker.gpu.model_work(cancel=cancel, on_wait=on_wait):
            return review(router, prompt)

    def write_image_tags(self, text: str) -> str:
        router = self.worker.router
        if not local_ollama(router):
            raise LookupError("Для составления запроса нужна локальная Ollama. Запрос можно ввести вручную.")
        messages = [{"role": "system", "content": (
            "Преобразуй описание изображения в теги на английском через запятую. "
            "Сохрани смысл, не добавляй и не удаляй детали. Верни только теги, без комментариев."
        )}, {"role": "user", "content": text}]
        with self.worker.gpu.model_work():
            for role in dict.fromkeys((router.cfg.images.prompt_writer_role, "small")):
                if role not in router.cfg.roles:
                    continue
                try:
                    result = router.chat(role, messages, think=False, num_predict=400, keep_alive=0)
                    break
                except ModelNotInstalled:
                    continue
            else:
                raise LookupError("Роль для составления запроса недоступна. Запрос можно ввести вручную.")
        tags = re.sub(r"<(think|analysis)>.*?</\1>", "", result.content, flags=re.IGNORECASE | re.DOTALL).strip()
        if not tags or CYRILLIC.search(tags) or re.search(r"</?(?:think|analysis)\b", tags, re.IGNORECASE):
            raise ValueError("Модель не вернула теги на английском. Запрос можно ввести вручную.")
        return tags

    def compose(self, value: ComposeImageInput) -> dict:
        if not value.description.strip():
            raise ValueError("Введите описание изображения")
        validate_art_content(value.description)
        validate_mature_mode(value.description, value.mature_mode)
        tags = self.write_image_tags(value.description)
        presets = self.worker.router.cfg.comfyui.presets
        preset = (chosen_preset(value.preset, value.checkpoint, presets) if value.preset
                  else find_preset(value.checkpoint, presets))
        prompt = prompt_with_prefix(tags, preset)
        validate_art_content(prompt)
        validate_mature_mode(value.description + "\n" + prompt, value.mature_mode)
        warning = self.review_art("\n".join(dict.fromkeys((value.description, prompt))))
        if len(prompt) > 4000:
            raise ValueError("Составленный запрос длиннее 4000 знаков")
        negative = value.negative_prompt.strip()
        if CYRILLIC.search(negative):
            negative = self.write_image_tags(negative)
        options = apply_preset({"checkpoint": value.checkpoint, "preset": value.preset,
                                "negative_prompt": negative}, presets)
        return {"prompt": prompt, "negative_prompt": options.get("negative_prompt", ""),
                "width": options.get("width", 1024), "height": options.get("height", 1024),
                "steps": options.get("steps", 25), "safety_warning": warning}

    def prepare_comfy(self, prompt, description, options, adapter, project_id, mature_mode, *, legacy=True):
        """Подготовить текст перед сохранением задачи и её параметров."""
        negative = options.get("negative_prompt", "")
        if not isinstance(negative, str):
            raise TypeError("Отрицательный запрос должен быть текстом")
        prompt, description = prompt.strip(), description.strip()
        if CYRILLIC.search(prompt) or not prompt:
            description = (description or prompt) if legacy else (prompt or description)
            if not description:
                raise ValueError("Введите описание изображения")
            composed = self.compose(ComposeImageInput(project_id=project_id, description=description,
                                    checkpoint=options.get("checkpoint"), negative_prompt=negative, mature_mode=mature_mode,
                                    preset=options.get("preset")))
            prompt = composed["prompt"]
            options = {**options, "negative_prompt": composed["negative_prompt"]}
        elif CYRILLIC.search(negative):
            options = {**options, "negative_prompt": self.write_image_tags(negative)}
        selected = adapter.validate(options)
        preset = next((item for item in adapter.presets if item.name == selected["preset"]), None)
        prompt = prompt_with_prefix(prompt, preset)
        validate_art_content(prompt)
        validate_mature_mode(description + "\n" + prompt, mature_mode)
        self.require_clip_language(prompt, selected["negative_prompt"])
        return prompt, description, selected

    @staticmethod
    def require_clip_language(prompt, negative):
        if not prompt.strip() or CYRILLIC.search(prompt) or CYRILLIC.search(negative):
            raise ValueError("Для ComfyUI составьте запрос заново или введите оба запроса на английском.")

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

    def image_provider(self, job, project, reference):
        adapter = require_provider(
            self.providers, job["provider"], cloud_enabled=self.worker.router.cfg.cloud.enabled,
            privacy=project["privacy"] if project else "confidential",
            confirmed=job.get("confirmed", False), reference=reference,
        )
        if adapter.external and scan(job["prompt"], self.worker.router.cfg.projects.sensitive_terms):
            raise PermissionError("Проверка приватности обнаружила чувствительный текст запроса")
        return adapter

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

    def restore_legacy_frames(self):
        """Восстановить карточки из собственных артефактов известных задач."""
        with self.worker.store.connection() as db:
            rows = db.execute("""SELECT t.*,j.options,p.windows_path FROM tasks t
                JOIN projects p ON p.id=t.project_id LEFT JOIN panel_jobs j ON j.task_id=t.id
                WHERE t.kind='image' AND t.status='done' AND t.archived=0 AND p.archived=0
                AND NOT EXISTS (SELECT 1 FROM image_trash WHERE task_id=t.id)""").fetchall()
        for row in rows:
            if self.worker.stop_event.is_set():
                return
            task_id = row["id"]
            entry = self.managed.entry(task_id, "image.png")
            if entry and entry["ready"] and self.managed.exists(entry):
                continue
            result = self.result(task_id)
            if not result or result["status"] != "done" or "image.png" not in result.get("files", ()):
                continue
            if not self.trash.internal_exists(task_id):
                continue
            job = json.loads(row["options"] or "{}")
            target = (entry or {}).get("windows_path") or job.get("windows_path") or row["windows_path"]
            with suppress(MediaSaveError):
                self.publish(row, result, target)

    def image_frame(self, task_id, job, generated, mime):
        png = decode_bitmap(generated, mime, max_bytes=self.result_limit)
        with Image.open(BytesIO(png), formats=["PNG"]) as image:
            dimensions = list(image.size)
        with self.workspace(task_id).open_file("image.png", "wb") as stream:
            stream.write(png)
            stream.flush()
            os.fsync(stream.fileno())
        mode = job.get("mature_mode")
        return {"status": "done", "files": ["image.png"], "provider": job["provider"],
                "dimensions": dimensions, "format": "PNG", "parameters": job.get("options", {}),
                **({"mature_mode": mode} if isinstance(mode, bool) else {}),
                **({"description": job["description"]} if job.get("description") else {})}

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

    def prepare_version(self, task, job, artifacts, stage, cancel):
        with self.worker.store.connection() as db:
            version = scene_version(db, task["id"])
        if not version or version["folder"]:
            return
        stage("scene_naming")
        router = self.worker.router
        if local_ollama(router):
            with self.worker.gpu.model_work(cancel=cancel):
                title = scene_name(router, task["request"])
        else:
            from ..studios.scene.model_versions import safe_title
            title = safe_title(" ".join(task["request"].split()[:5])) or "3D Model"
        with self.managed.directory(job["windows_path"], "3d", create=True) as fd:
            existing = os.listdir(fd)
        with self.worker.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            assign_scene_version(db, task["id"], title, existing)

    def neural_review(self, output, prompt, reference, cancel):
        router = self.worker.router
        role = router.cfg.roles.get("vision")
        if not local_ollama(router) or not role or role.model != "qwen3-vl:4b":
            return {"status": "unavailable"}
        try:
            entry = next((entry for entry in load_registry() if entry.component == "Ollama qwen3-vl"
                          and entry.version == "4b (a1b29c246319)" and entry.use == "model"
                          and not violation(entry, "commercial")), None)
            if entry is None:
                return {"status": "unavailable"}
            cfg = router.cfg.model_copy(deep=True)
            cfg.cloud.enabled = False
            cfg.ollama.timeout_s = min(cfg.ollama.timeout_s, 30)
            with self.worker.gpu.model_work(cancel=cancel), httpx.Client(trust_env=False) as client:
                inventory = client.get(cfg.ollama.base_url.rstrip("/") + "/api/tags", timeout=2)
                inventory.raise_for_status()
                if not any(item.get("name") == role.model and str(item.get("digest")).startswith("a1b29c246319")
                           for item in inventory.json()["models"]):
                    return {"status": "unavailable"}
                review = review_image(output.resolve("front.png"), SceneRequirements(description=prompt),
                                      Router(cfg, client), reference=reference)
            if review.assessable:
                return {"status": "assessed", "score": 5 if review.passed else 1,
                        "detail": review.explanation}
        except (AgentOSError, ToolError, OSError, ValueError, TypeError, KeyError, httpx.HTTPError):
            pass
        return {"status": "unavailable"}

    def scene(self, task, job, reference, artifacts, stage, cancel):
        router = self.worker.router
        if provider := job.get("neural_provider"):
            work = Workspace(artifacts.root.parent / "neural")
            with work.open_file("reference.png", "wb") as stream:
                stream.write(reference)
            request = NeuralRequest(provider=provider, reference="reference.png", seed=job["asset_seed"],
                                    rig=job["rig"])
            report = NEURAL_PROVIDERS.run(
                request, work.root, router.cfg, self.worker.gpu, cancel=cancel,
                progress=lambda name, percent: stage("neural_" + name, percent),
            )
            output = Workspace(work.resolve(request.request_id))
            files = ["model.glb", "model.blend", "front.png", "scene-report.json"]
            for original, target in (("finished.glb", "model.glb"), ("finished.blend", "model.blend")):
                output.resolve(original).rename(output.resolve(target, writable=True))
            after = report["finish"]["after"]
            report["validity"] = {"checks": {"watertight": after["watertight"], "single_shell": after["shells"] == 1}}
            report["validity"]["status"] = "passed" if all(report["validity"]["checks"].values()) else "failed"
            report["critic"] = self.neural_review(output, task["request"], reference, cancel)
            report["ranking"] = neural_score(report)
            with output.open_file("scene-report.json", "w") as stream:
                json.dump(report, stream, ensure_ascii=False)
            usage = {key: report[key] for key in ("profile", "commercial_ok", "license_reasons") if key in report}
            if job.get("personal_only"):
                usage.update(profile="personal", commercial_ok=False,
                             license_reasons=list(dict.fromkeys(usage.get("license_reasons", []) + job["personal_only"])))
            if usage:
                files.append("scene-manifest.json")
                report.update(usage, files=files)
                for filename, data in (("scene-report.json", report), ("scene-manifest.json", usage | {"files": files})):
                    with output.open_file(filename, "w") as stream:
                        json.dump(data, stream, ensure_ascii=False)
            result = self.prepare_asset_result(task, job, reference, artifacts, stage, output, report, files)
            return result | {"ranking": report["ranking"]} | usage
        if product := job.get("product_source"):
            origin = self.worker.store.task(product)
            if origin["project_id"] != task["project_id"] or origin["kind"] != "scene" or origin["status"] != "done":
                raise ToolError("Исходная модель недоступна в этом проекте.")
            if reason := self.sale_restriction(product):
                raise ToolError(reason)
            settings = ProductRequest.model_validate(job["product_settings"])
            artifact = "model.glb" if settings.action == "figurine" else "model.stl"
            self.artifact(product, artifact)
            source = self.read_artifact(product, artifact, EXPORT_LIMIT)
            return prepare_product(artifacts, source, settings.action, settings, router.cfg, stage)
        if "template" in job:
            result = render_organizer(job["template"], artifacts.root.parent / "scene-work", router.cfg.sandbox, stage)
            self.event(task["id"], "scene_geometry", {"status": "ok", "attempt": 1})
            prepared = self.prepare_scene_result(result, artifacts, stage, "openscad")
            if job["template"]["id"] in PRINT_DESIGNS:
                stage("geometry", 1)
                printed = inspect_print(artifacts, "model.stl", router.cfg.sandbox, router.cfg.print)
                prepared["print"] = printed["print"]
                prepared["files"].append("print-report.json")
                if printed["3mf"]:
                    prepared["files"].append(printed["3mf"])
            return {**prepared, "route": job.get("route")}
        kit = job.get("asset") == "character" and job.get("character_engine") == "kit"
        if job.get("prop_catalog"):
            return self.prop_scene(task, job, reference, artifacts, stage, cancel)
        if kit:
            return self.kit_scene(task, job, reference, artifacts, stage, cancel)
        if not local_ollama(router) or not scene_image_available():
            raise RuntimeError("Требуются локальная Ollama и Docker-образ 3D")
        cfg = router.cfg.model_copy(deep=True)
        cfg.cloud.enabled = False
        def on_wait(reason):
            self.event(task["id"], "stage", {"stage": "gpu_wait", "reason": reason})

        with self.worker.gpu.model_work(on_wait=on_wait, cancel=cancel), httpx.Client(trust_env=False) as client:
            routed = Router(cfg, client)
            if not job.get("asset"):
                return self.render_scene(task, job, reference, artifacts, stage, cancel, routed)
            spec, observation, model = build_asset_spec(
                task["request"], job["features"], reference, job["asset"], routed, stage,
                lambda photo: self.event(task["id"], "scene_photo", {
                    "status": "ok", "description": photo.silhouette, "observation": photo.model_dump()}))
            requested = requested_features(task["request"], job["features"], routed)
        spec = vary_legacy(spec, job, task["request"])
        data = {"spec": spec.model_dump(), "prompt": task["request"], "features": job["features"], "provider": "blender-procedural",
                "interpreter": model, "reference": observation.model_dump() if observation else None,
                "requested_features": requested,
                "reference_sha256": hashlib.sha256(reference).hexdigest() if reference else None}
        self.event(task["id"], "scene_spec", data)
        work, report = render_asset(artifacts.root.parent / "scene-work", cfg.sandbox, stage, data, reference)
        files = [*ASSET_FILES, *(["pose.png"] if spec.rigged else [])]
        return self.prepare_asset_result(task, job, reference, artifacts, stage, work, report, files)

    def kit_scene(self, task, job, reference, artifacts, stage, cancel):
        router = self.worker.router
        cfg = router.cfg.model_copy(deep=True)
        cfg.cloud.enabled = False
        if job.get("edited_spec"):
            data = {"provider": "blender-kit", "spec": job["edited_spec"], "prompt": task["request"],
                    "features": [], "requested_features": [], "negative_constraints": [], "reference": None,
                    "reference_sha256": None, "interpreter": "edit-rules", "interpreter_fallback": None}
        elif local_ollama(router):
            with self.worker.gpu.model_work(cancel=cancel), httpx.Client(trust_env=False) as client:
                data = prepare_kit(task["request"], job["features"], reference, Router(cfg, client), stage,
                                   lambda photo: self.event(task["id"], "scene_photo", {
                                       "status": "ok", "description": photo.silhouette,
                                       "observation": photo.model_dump(),
                                   }))
        elif reference:
            raise ToolError("Для анализа референса требуется локальная Ollama и роль vision.")
        else:
            data = prepare_kit(task["request"], job["features"], None, None, stage)
        if not job.get("edited_spec") and job.get("asset_style"):
            data["spec"]["body"]["style"] = job["asset_style"]
        if not job.get("edited_spec") and job.get("body_base") == "makehuman":
            body = data["spec"]["body"]
            data["spec"]["cc0_preset"] = ("child" if body["species"] == "child" else
                                          "female" if body["build"] == "feminine" else "male")
        if not job.get("edited_spec") and (seed := job.get("asset_seed")) is not None:
            data["spec"]["seed"] = seed
            if not data["spec"]["body"].get("chunky") and not re.search(
                    r"head|limb|голов|пропорц", task["request"], re.IGNORECASE):
                data["spec"]["body"]["head_scale"] = .96 + (seed % 13) / 100
        self.event(task["id"], "scene_spec", data)
        work, report = render_kit(artifacts.root.parent / "scene-work", cfg.sandbox, stage, data, reference,
                                  cc0_body_dir=cfg.cc0_body_dir)
        report["kit_review"] = {"status": "not_configured"}
        if local_ollama(router) and cfg.roles.get("vision") and cfg.roles["vision"].model == "qwen3-vl:4b":
            stage("vision", 1)
            with self.worker.gpu.model_work(cancel=cancel), httpx.Client(trust_env=False) as client:
                report["kit_review"] = review_kit(work, report, Router(cfg, client), client)
        if report["kit_review"]["status"] == "not_configured":
            report["kit_review"]["detail"] = "Не настроено на этой машине: нужна локальная qwen3-vl:4b (a1b29c246319)."
        report["ranking"] = rank_kit(report)
        with work.open_file("scene-report.json", "w") as stream:
            json.dump(report, stream, ensure_ascii=False)
        result = self.prepare_asset_result(task, job, reference, artifacts, stage, work, report, list(KIT_FILES))
        return result | {"ranking": report["ranking"], "kit_review": report["kit_review"]}

    def prop_scene(self, task, job, reference, artifacts, stage, cancel):
        router = self.worker.router
        cfg = router.cfg.model_copy(deep=True)
        cfg.cloud.enabled = False
        options = {"dimensions_mm": job.get("dimensions_mm"), "preset": job["prop_preset"], "reference": reference}
        options.update(style=job.get("asset_style"), seed=job.get("asset_seed"))
        prompt, features = task["request"], job["features"]
        if local_ollama(router):
            with self.worker.gpu.model_work(cancel=cancel), httpx.Client(trust_env=False) as client:
                data = prepare_prop(prompt, features, Router(cfg, client), stage, **options)
        elif reference:
            raise ToolError("Для анализа референса нужна локальная роль vision.")
        else:
            data = prepare_prop(prompt, features, None, stage, **options)
        work, report = render_prop(artifacts.root.parent / "scene-work", cfg.sandbox, stage, data)
        return self.prepare_asset_result(task, job, reference, artifacts, stage, work, report, list(PROP_FILES))

    def prepare_asset_result(self, task, job, reference, artifacts, stage, work, report, files):
        stage("prepare_result", 1)
        for name in files:
            with work.open_file(name, "rb") as stream:
                content = stream.read(EXPORT_LIMIT + 1)
            if not content or len(content) > EXPORT_LIMIT:
                raise ToolError("Файл Blender пуст или превышает лимит экспорта.")
            if name.endswith(".png"):
                content = decode_bitmap(content, "image/png")
            if name == "scene-report.json":
                # F3.2: в сам отчёт рядом с измерениями валидности кладём поле качества.
                content = json.dumps(report_with_quality(json.loads(content)),
                                     ensure_ascii=False).encode("utf-8")
            with artifacts.open_file(name, "wb") as stream:
                stream.write(content)
        if reference:
            with artifacts.open_file("scene-reference.png", "wb") as stream:
                stream.write(reference)
            files.append("scene-reference.png")
        checks = report.get("validity", {}).get("checks", {})
        failed = [key for key, ok in checks.items() if not ok]
        self.event(task["id"], "scene_geometry", {"status": "failed" if failed else "ok", "attempt": 1,
                                                "detail": ", ".join(failed) if failed else ""})
        # F3.2: валидность и качество — разные поля. Сборка и импорт GLB не говорят,
        # что модель хорошая: оценку ставит набор evals/3d и владелец.
        return {"status": "done", "backend": "blender", "files": files, "attempts": 1, "asset": report,
                "coverage": report["coverage"], "route": job.get("route"),
                "character_engine": job.get("character_engine"),
                "visual_review": False, "quality": quality_state()}

    def render_scene(self, task, job, reference, artifacts, stage, cancel, router):
        requirements = SceneRequirements(description=task["request"], features=job["features"],
                                         dimensions_mm=job["dimensions_mm"], hole_count=job.get("hole_count"),
                                         hole_diameters_mm=job.get("hole_diameters_mm") or [],
                                         hole_diameter_mm=job.get("hole_diameter_mm"),
                                         hole_tolerance_mm=job.get("hole_tolerance_mm"),
                                         min_wall_mm=job.get("min_wall_mm"))
        if reference is not None:
            stage("describe_photo", 1)
            photo = describe_photo("reference.png", artifacts.root, router, layout=job["backend"] == "openscad")
            self.event(task["id"], "scene_photo", {"status": "ok", "attempt": 1, "description": photo.description,
                                                  "features": photo.features,
                                                  "scale_confirmed": bool(photo.scale_evidence.strip() and photo.dimensions_mm)})
            requirements.description += "\nОписание референса: " + photo.description
            requirements.features.extend(photo.features)
            if requirements.dimensions_mm is None and photo.scale_evidence.strip():
                requirements.dimensions_mm = photo.dimensions_mm
        run = artifacts.root.parent
        result = build_scene(requirements, router, run / "scene-state", run / "scene-work",
                             backend=job["backend"], cancel_event=cancel,
                             interrupt_event=self.worker.stop_event, on_stage=stage,
                             reference=reference if job["backend"] == "openscad" else None,
                             on_check=lambda name, attempt, value: self.event(
                                 task["id"], "scene_" + name, {"attempt": attempt, **value}),
                             on_preview=lambda attempt, path, digest: self.event(task["id"], "vision_input", {
                                 "attempt": attempt, "path": path, "sha256": digest}))
        return self.prepare_scene_result(result, artifacts, stage, job["backend"], requirements)

    def prepare_scene_result(self, result, artifacts, stage, backend, requirements=None):
        stage("prepare_result", result.attempts)
        files = []
        work = Workspace(result.workspace)
        for name, relative in (("model.stl", result.mesh), ("preview.png", result.image)):
            if relative is None:
                continue
            with work.open_file(relative, "rb") as stream:
                data = stream.read(EXPORT_LIMIT + 1)
            if len(data) > EXPORT_LIMIT:
                raise ValueError("Экспорт превышает лимит")
            if name == "preview.png":
                data = decode_bitmap(data, "image/png")
            with artifacts.open_file(name, "wb") as stream:
                stream.write(data)
            files.append(name)
        source = {}
        if backend == "openscad" and result.status in {"done", "geometry_only"} and result.source:
            source_files(artifacts.root).write(SCAD_NAME, result.source)
            files.append(SCAD_NAME)
            source["source_sha256"] = hashlib.sha256(result.source).hexdigest()
        geometry = result.geometry or {}
        return {"status": result.status, "attempts": result.attempts, "files": files,
                "backend": backend, "visual_review": result.checks.get("vision", {}).get("status") == "ok",
                # T19.11: что измерено в контейнере и какие проверки недоступны (с причиной).
                "geometry": {key: geometry.get(key) for key in (
                    "extents", "watertight", "normals", "shells", "genus", "volume_mm3", "holes", "cavities", "wall")}
                if geometry else None,
                "checks": result.checks, "unavailable": unavailable_checks(result.checks),
                "hole_requirements": hole_feedback(geometry, requirements)
                if requirements and (requirements.hole_count is not None or requirements.hole_diameter_mm is not None
                                     or requirements.hole_diameters_mm) else None,
                "feedback": result.failure["reason"] if result.failure else result.feedback,
                "failure": result.failure, **source}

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

    def scene_result(self, task):
        result = self._scene_result(task)
        if result is None:
            return None
        files = [name for name in result.get("files", ()) if name != SCAD_NAME]
        reason = "not_openscad" if result.get("backend") != "openscad" else "not_completed"
        source = {"status": "unavailable", "reason": reason}
        if self.completed_openscad(task, result):
            data = self.read_scad(task, result)
            source = {"status": "unavailable", "reason": "source_not_verified"}
            if data:
                url = f'/media/{task["id"]}/{SCAD_NAME}'
                if task["project_id"] is not None:
                    url += "?" + urlencode({"project_id": task["project_id"]})
                files.append(SCAD_NAME)
                source = {"status": "available", "name": SCAD_NAME, "download_url": url,
                          "sha256": hashlib.sha256(data).hexdigest()}
        if result.get("asset") and task["status"] == "done" and "model.blend" in files:
            url = f'/media/{task["id"]}/model.blend'
            if task["project_id"] is not None:
                url += "?" + urlencode({"project_id": task["project_id"]})
            source = {"status": "available", "name": "model.blend", "download_url": url}
        with self.worker.store.connection() as db:
            rated = owner_quality(db, task["id"])
        return {**result, "files": files, "source": source, "sale_restriction": self.sale_restriction(task["id"]), **({"quality": rated} if rated else {})}

    @staticmethod
    def completed_openscad(task, result) -> bool:
        return (task["kind"] == "scene" and task["status"] in {"done", "failed"} and result is not None
                and result.get("status") in {"done", "geometry_only"} and result.get("backend") == "openscad")

    def read_scad(self, task, result):
        if not self.completed_openscad(task, result):
            return None
        task_id = task["id"]
        run = self.worker.data_dir / "runs" / task_id
        digest = result.get("source_sha256")
        if SCAD_NAME not in result.get("files", ()) and digest is None:
            return legacy_scad(run, result, self.latest(task_id, "scene_script") or {})
        if not digest or SCAD_NAME not in result.get("files", ()):
            return None
        with suppress(OSError, ToolError, ValueError):
            data = source_files(run / "media").read(SCAD_NAME)
            if data and hashlib.sha256(data).hexdigest() == digest:
                return data
        with suppress(OSError, ProjectPathError):
            entry = self.managed.entry(task_id, SCAD_NAME)
            if entry and entry["ready"] and entry["digest"] == digest:
                data = self.managed.read(entry, EXPORT_LIMIT)
                if data and hashlib.sha256(data).hexdigest() == digest:
                    return data
        return None

    def _scene_result(self, task):
        """Добавить диагностику архивной задачи при чтении, сохранив исходные события."""
        task_id = task["id"]
        result = self.result(task_id)
        if task["status"] != "failed":
            return result
        if result and result.get("failure"):
            data_dir = self.worker.data_dir / "runs" / task_id / "scene-state"
            diagnose = recorded_openscad_failure if result.get("backend") == "openscad" else recorded_blender_failure
            failure = diagnose(data_dir, result["failure"])
            if failure is result["failure"]:
                return result
            return {**result, "failure": failure, "feedback": failure["reason"]}
        if result and result["status"] == "agent_failed":
            data_dir = self.worker.data_dir / "runs" / task_id / "scene-state"
            failure = archived_model_failure(data_dir, result.get("attempts"), result.get("feedback", ""))
            if result.get("backend") == "blender":
                failure = recorded_blender_failure(data_dir, failure)
        else:
            stage = self.latest(task_id, "stage") or {}
            name = stage.get("stage")
            attempt = stage.get("attempt") or (result or {}).get("attempts") or (1 if name == "describe_photo" else None)
            error = (self.latest(task_id, "error") or {}).get("type", "")
            if result and result["status"] == "review_failed":
                name, error = "review", "review_failed"
            failure = scene_failure(name, attempt, error)
        if result is None:
            with self.worker.store.connection() as db:
                job = db.execute("SELECT options FROM panel_jobs WHERE task_id=?", (task_id,)).fetchone()
            backend = json.loads(job["options"]).get("backend") if job else None
            result = {"status": "failed", "backend": backend, "files": []}
        return {**result, "feedback": failure["reason"], "failure": failure}

    def series(self, task_id) -> dict | None:
        """Серия кадра и его параметры (seed) из сохранённого задания."""
        with self.worker.store.connection() as db:
            row = db.execute("SELECT options FROM panel_jobs WHERE task_id=?", (task_id,)).fetchone()
        options = json.loads(row["options"]) if row else {}
        if not options.get("series_id"):
            return None
        return {"id": options["series_id"], "index": options.get("series_index", 0),
                "size": options.get("series_size", 1), "seed": options.get("options", {}).get("seed")}

    def prompt_history(self, project_id: str | None, limit: int = 20) -> list[dict]:
        """T19.10: последние разные запросы изображений проекта с параметрами для повтора (без seed).

        Только задачи этого проекта (или задачи без проекта при project_id=None): история
        одного проекта не видна из другого.
        """
        with self.worker.store.connection() as db:
            rows = db.execute(
                "SELECT tasks.request, tasks.created, panel_jobs.options FROM tasks "
                "JOIN panel_jobs ON panel_jobs.task_id=tasks.id WHERE tasks.kind='image' AND tasks.archived=0 "
                "AND tasks.project_id IS ? ORDER BY tasks.created DESC, tasks.rowid DESC LIMIT 500",
                (project_id,)).fetchall()
        history: dict[str, dict] = {}
        for row in rows:
            entry = history.get(row["request"])
            if entry is not None:
                entry["count"] += 1
                continue
            if len(history) >= limit:
                continue
            job = json.loads(row["options"] or "{}")
            options = {key: value for key, value in (job.get("options") or {}).items()
                       if key in HISTORY_FIELDS}
            history[row["request"]] = {"prompt": row["request"], "provider": job.get("provider"),
                                       "description": job.get("description", ""),
                                       "options": options, "last_used": row["created"], "count": 1}
        return list(history.values())

    def export_parameters(self, task_id: str) -> dict:
        """Параметры готового кадра для воспроизведения: запрос, отправленный текст, seed и граф."""
        from ..studios.image.comfyui import prompt_with_prefix

        task = self.artifact(task_id, "image.png")
        result = self.result(task_id)
        parameters = dict(result.get("parameters") or {})
        presets = getattr(getattr(self.worker.router.cfg, "comfyui", None), "presets", [])
        preset = next((item for item in presets if item.name == parameters.get("preset")), None)
        with self.worker.store.connection() as db:
            job = db.execute("SELECT options FROM panel_jobs WHERE task_id=?", (task_id,)).fetchone()
        description = json.loads(job["options"]).get("description", "") if job else ""
        return {"generator": "Agent-OS", "task_id": task_id, "created": task["created"],
                **({"description": description} if description else {}),
                "provider": result.get("provider"), "prompt": task["request"],
                "prompt_sent": prompt_with_prefix(task["request"], preset) if preset else task["request"],
                **{key: parameters.get(key) for key in EXPORT_FIELDS if key in parameters},
                "dimensions": result.get("dimensions")}

    def latest(self, task_id, component):
        with self.worker.store.connection() as db:
            row = db.execute("SELECT payload FROM events WHERE task_id=? AND component=? "
                             "ORDER BY sequence DESC LIMIT 1", (task_id, component)).fetchone()
        return json.loads(row["payload"]) if row else None

    def can_retry_image(self, task_id):
        saving = self.latest(task_id, "media_save") or {}
        result = self.result(task_id) or {}
        return bool(saving.get("error") and "image.png" in result.get("files", ())
                    and (self.trash.internal_exists(task_id) or self.trash.exists(task_id)))

    def scene_status(self, task_id):
        with self.worker.store.connection() as db:
            job = db.execute("SELECT options FROM panel_jobs WHERE task_id=?", (task_id,)).fetchone()
            version = scene_version(db, task_id)
        options = json.loads(job["options"]) if job else {}
        return {"backend": options.get("backend"), "has_reference": options.get("has_reference"),
                "route": options.get("route"), "version": version,
                "character_engine": options.get("character_engine"),
                "prop_engine": options.get("prop_engine"), "asset_style": options.get("asset_style"),
                "body_base": options.get("body_base"),
                "candidate": candidate(options),
                **({"template": options["template"]} if "template" in options else {}),
                **{name: self.latest(task_id, "scene_" + name)
                   for name in ("photo", "geometry", "visual", "script")}}

    def image_result(self, task_id):
        result = self.result(task_id)
        if result and "image.png" in result.get("files", ()) and not self.trash.available(task_id):
            return {**result, "files": []}
        return result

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


def media_routes(worker, authorize):
    routes = APIRouter(dependencies=[Depends(authorize)])
    media = worker.media

    @routes.get("/scene/capabilities")
    def scene_capabilities():
        try:
            roles = installed_roles(worker.router)
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            roles = {}
        return {"docker_image": SCENE_IMAGE, "image_available": scene_image_available(),
                "cc0_body": cc0_available(worker.router.cfg.cc0_body_dir), "default_body": worker.router.cfg.default_body,
                "asset_image": docker_image_available(ASSET_IMAGE),
                "asset_model": roles.get("fast", roles.get("coder", False)),
                "coder": roles.get("coder", False), "critic": roles.get("heavy", False),
                "vision": roles.get("vision", False)}

    @routes.get("/images/safety")
    def art_review_status():
        try:
            ready = installed_roles(worker.router).get("small", False)
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            ready = False
        return {"warning": None if ready else OFFLINE_WARNING}

    @routes.get("/images/presets")
    def list_presets():
        return [{"name": item.name, "title": item.title} for item in worker.router.cfg.comfyui.presets]

    @routes.get("/images/providers")
    def image_providers():
        providers = []
        for key, adapter in media.providers.items():
            capabilities = adapter.capabilities() if hasattr(adapter, "capabilities") else None
            available = (capabilities.get("online", False) and bool(capabilities.get("checkpoints"))
                         if capabilities is not None and not adapter.external
                         else provider_ready(adapter, worker.router.cfg.cloud.enabled))
            providers.append({"id": key, "name": adapter.name, "destination": adapter.destination,
                              "external": adapter.external, "accepts_reference": adapter.accepts_reference,
                              "available": available,
                              **({"capabilities": capabilities} if capabilities is not None else {})})
        return {"providers": providers}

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

    def project_scene(task_id, project_id):
        project(project_id)
        try:
            scene_task = worker.store.task(task_id)
        except KeyError as error:
            raise HTTPException(404, "Сцена проекта не найдена.") from error
        if (scene_task["project_id"] != project_id or scene_task["kind"] != "scene"
                or scene_task["status"] != "done" or scene_task["archived"]):
            raise HTTPException(404, "Готовая сцена проекта не найдена.")
        return scene_task

    @routes.get("/scene/variants/{group}")
    def scene_variants(group: str, project_id: str):
        project(project_id)
        if not re.fullmatch(r"[a-f0-9]{32}", group):
            raise HTTPException(404, "Группа вариантов не найдена.")
        with worker.store.connection() as db:
            rows = variant_rows(db, project_id, group)
        if not rows:
            raise HTTPException(404, "Группа вариантов не найдена.")
        if rows[0].get("neural") or rows[0].get("kit"):
            for row in rows:
                row["ranking"] = (media.result(row["id"]) or {}).get("ranking") if row["status"] == "done" else None
            rows.sort(key=lambda row: (row["archived"], row["ranking"] is None,
                                       -(row["ranking"] or {}).get("total", 0), row["index"]))
            if rows[0].get("kit") and all(row["archived"] or row["status"] in {"done", "failed", "cancelled"} for row in rows):
                best = next((row for row in rows if not row["archived"] and row["ranking"]), None)
                if best:
                    best["best"] = True
        return rows

    @routes.post("/scene/tasks/{task_id}/rating")
    def rate_scene(task_id: str, value: SceneRating):
        critic = ((media.result(task_id) or {}).get("kit_review") or {}).get("overall")
        critic = ((media.result(task_id) or {}).get("kit_review") or {}).get("overall")
        project_scene(task_id, value.project_id)
        with worker.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM tasks WHERE id=? AND project_id=? AND archived=0 AND status='done'",
                              (task_id, value.project_id)).fetchone():
                raise HTTPException(404, "Готовая сцена проекта не найдена.")
            db.execute("INSERT INTO scene_ratings VALUES(?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now')) "
                       "ON CONFLICT(task_id) DO UPDATE SET rating=excluded.rating,updated=excluded.updated",
                       (task_id, value.rating))
            if value.criteria is not None or type(critic) is int:
                delta = value.rating - critic if type(critic) is int else None
                db.execute("INSERT INTO scene_rating_details VALUES(?,?,?) ON CONFLICT(task_id) DO UPDATE SET "
                           "criteria=CASE WHEN excluded.criteria='null' THEN criteria ELSE excluded.criteria END, "
                           "critic_delta=excluded.critic_delta",
                           (task_id, value.criteria.model_dump_json() if value.criteria else "null", delta))
            return owner_quality(db, task_id)

    @routes.post("/scene/tasks/{task_id}/product", status_code=201)
    def start_product(task_id: str, value: ProductRequest):
        origin = project_scene(task_id, value.project_id)
        if reason := media.sale_restriction(task_id):
            raise HTTPException(403, reason)
        selected = project(value.project_id)
        artifact = "model.glb" if value.action == "figurine" else "model.stl"
        try:
            media.artifact(task_id, artifact)
        except KeyError as error:
            raise HTTPException(422, "У исходной задачи нет подходящего экспорта.") from error
        image = ASSET_IMAGE if value.action == "figurine" else SCENE_IMAGE
        if not docker_image_available(image) or not scene_image_available():
            raise HTTPException(503, "Требуются локальные образы для обработки 3D.")
        options = {"backend": "openscad", "product_source": task_id, "product_settings": value.model_dump(),
                   "windows_path": selected["windows_path"], "revision_of": task_id}
        return {"id": worker.enqueue("Подготовка товара · " + origin["request"], "", value.project_id, "scene", options)}

    forge_root = worker.data_dir / "part-forge"

    def forge_record(identifier, project_id):
        project(project_id)
        if not re.fullmatch(r"forge-[a-f0-9]{32}", identifier):
            raise HTTPException(404, "Кандидат не найден.")
        try:
            ws = Workspace(forge_root / identifier, create=False)
            with ws.open_file("candidate.json") as stream:
                record = json.load(stream)
        except (OSError, ToolError) as error:
            raise HTTPException(404, "Кандидат не найден.") from error
        if record["project_id"] != project_id:
            raise HTTPException(404, "Кандидат не найден.")
        return ws, record

    @routes.post("/scene/forge", status_code=201)
    def create_forge(value: ForgeRequest):
        project(value.project_id)
        router = worker.router
        role = router.cfg.roles.get("coder")
        if not local_ollama(router) or not role or role.model != "qwen3-coder:30b":
            raise HTTPException(503, "Не настроено на этой машине: нужна локальная qwen3-coder:30b (06c1097efce0).")
        try:
            licensed = any(entry.component == "Ollama qwen3-coder" and entry.version == "30b (06c1097efce0)"
                           and not violation(entry, "commercial") for entry in load_registry())
            cfg = router.cfg.model_copy(deep=True)
            cfg.cloud.enabled = False
            cfg.roles["coder"].timeout_s = min(role.timeout_s, 120)
            with worker.gpu.model_work(), httpx.Client(trust_env=False) as client:
                inventory = client.get(cfg.ollama.base_url.rstrip("/") + "/api/tags", timeout=2)
                inventory.raise_for_status()
                if not licensed or not any(item.get("name") == role.model and str(item.get("digest")).startswith("06c1097efce0")
                                           for item in inventory.json()["models"]):
                    raise HTTPException(503, "Не настроено на этой машине: нужна допущенная qwen3-coder:30b (06c1097efce0).")
                source = Router(cfg, client).chat("coder", [
                    {"role":"system", "content": "Reply with raw Python only. One function def generate(): with a single "
                     "return list of literal tuples. First operation box/oval, then optional transforms. "
                     "Allowed: (box or oval, centerX,Y,Z,sizeX,Y,Z), (bevel,offset), (mirror,), "
                     "(array,count,dx,dy,dz), (subdivide,1), (displace,value). Sizes in fractions of height. "
                     "Fit entirely in +/-0.09 on each axis. No imports, comments, calls or loops."},
                    {"role":"user", "content": value.slot + ": " + value.prompt},
                ], num_predict=450, max_retries=0).content.strip()
            ws, record = generate_candidate(forge_root, value.project_id, value.prompt, value.slot, source,
                                            role.model, audit_timestamp(), cfg.sandbox)
            record["review"] = media.neural_review(ws, value.prompt, None, None)
            with ws.open_file("candidate.json", "xb") as stream:
                stream.write(json.dumps(record, ensure_ascii=False).encode("utf-8"))
            return record
        except (AgentOSError, httpx.HTTPError) as error:
            raise HTTPException(503, "Не настроено на этой машине: нужна доступная Ollama с qwen3-coder:30b.") from error
        except (SyntaxError, OSError, TypeError, ValueError, ToolError) as error:
            raise HTTPException(422, "Кандидат отклонён генератором, геометрией или окружением.") from error

    @routes.get("/scene/forge/{identifier}/preview")
    def forge_preview(identifier: str, project_id: str):
        ws, _ = forge_record(identifier, project_id)
        with ws.open_file("front.png", "rb") as stream:
            return Response(decode_bitmap(stream.read(MAX_UPLOAD+1), "image/png"), media_type="image/png")

    @routes.post("/scene/forge/{identifier}/approve")
    def approve_forge(identifier: str, value: ForgeApproval):
        _, record = forge_record(identifier, value.project_id)
        try:
            return approve(record, value.confirmed)
        except RuntimeError as error:
            raise HTTPException(409, "Публикация кандидата недоступна.") from error
        except (PermissionError, ValueError, OSError, ToolError) as error:
            raise HTTPException(409, str(error)) from error

    @routes.get("/scene/neural/status")
    def neural_scene_status():
        return NEURAL_PROVIDERS.status(worker.router.cfg)

    @routes.post("/scene/neural/tasks", status_code=201)
    async def enqueue_neural(request: Request):
        value, reference = await media_input(request, NeuralSceneInput)
        selected = project(value.project_id)
        if not selected or reference is None or not value.prompt.strip():
            raise HTTPException(422, "Выберите проект, название и референс.")
        reasons, _folder, detail = NEURAL_PROVIDERS.provider_state(value.provider, worker.router.cfg)
        if reasons:
            raise HTTPException(503, detail)
        options = {"backend": "blender", "windows_path": selected["windows_path"],
                   "neural_provider": value.provider, "rig": value.rig,
                   "route": {"mode": "neural", "engine": "blender"}}
        usage = NEURAL_PROVIDERS.usage(value.provider, worker.router.cfg)
        if not usage["commercial_ok"]:
            options["personal_only"] = usage["license_reasons"]
        jobs = candidate_jobs(value.prompt, options, reference, value.variants)
        ids = worker.enqueue_many(value.project_id, "scene", jobs)
        return {"id": ids[0], "ids": ids}

    @routes.get("/scene/templates")
    def scene_templates(expanded: bool = False):
        return catalog(expanded=expanded)

    def enqueue_template(project_id, parameters, template_id, parent=None, *, route=None, prompt=None):
        selected_project = project(project_id)
        try:
            schema, template_title, _ = VERSIONS[template_id]
            validated = schema.model_validate(parameters)
        except ValidationError as error:
            issue = error.errors(include_input=False)[0]
            field = ".".join(map(str, issue["loc"]))
            message = issue["msg"].removeprefix("Value error, ") if not field else f"Проверьте параметр {field[:48]}."
            raise HTTPException(422, message) from error
        if not scene_image_available():
            raise HTTPException(503, f"Требуется локальный Docker-образ {SCENE_IMAGE}")
        options = {"backend": "openscad", "template": template_record(validated, parent, template_id)}
        if route:
            options["route"] = route
        if selected_project:
            options["windows_path"] = selected_project["windows_path"]
        title = f"Пересборка · {template_title}" if parent else prompt or template_title
        return {"id": worker.enqueue(title, "", project_id, "scene", options)}

    @routes.post("/scene/template-tasks", status_code=201)
    def start_template(value: TemplateStart):
        if value.template_id not in VERSIONS or value.template_version != TEMPLATE_VERSION:
            raise HTTPException(404, "Версия шаблона недоступна.")
        return enqueue_template(value.project_id, value.parameters, value.template_id)

    @routes.post("/scene/tasks/{task_id}/rebuild", status_code=201)
    def rebuild_template(task_id: str, value: TemplateChanges):
        try:
            task = worker.store.task(task_id)
        except KeyError as error:
            raise HTTPException(404, "Сцена не найдена.") from error
        if task["project_id"] != value.project_id or task["kind"] != "scene":
            raise HTTPException(404, "Сцена не найдена.")
        result = media.result(task_id) or {}
        template = result.get("template")
        if task["status"] != "done" or not media.completed_openscad(task, result) or not supported(template):
            raise HTTPException(409, "Пересборка доступна для готовой сцены поддерживаемого шаблона.")
        return enqueue_template(value.project_id, {**template["parameters"], **value.parameters}, template["id"], task_id)

    @routes.post("/scene/tasks", status_code=201)
    async def enqueue_scene(request: Request):
        from starlette.concurrency import run_in_threadpool

        value, reference = await media_input(request, SceneInput)
        selected_project = project(value.project_id)
        if value.revision_of:
            try:
                previous = worker.store.task(value.revision_of)
            except KeyError as error:
                raise HTTPException(404, "Исходная сцена не найдена.") from error
            if not selected_project or previous["project_id"] != value.project_id or previous["kind"] != "scene":
                raise HTTPException(404, "Исходная сцена не найдена.")
            if previous["status"] != "done":
                raise HTTPException(409, "Исходная сцена ещё не готова.")
        if (not value.prompt.strip() or value.dimensions_mm and not all(0 < size <= 100_000 for size in value.dimensions_mm)
                or any(len(feature) > 200 for feature in value.features)):
            raise HTTPException(422, "Проверьте описание, габариты и список признаков")
        if value.asset and value.backend == "openscad":
            raise HTTPException(422, "Игровые модели требуют Blender.")
        requested = value.backend
        backend, mode, auto = scene_route(requested, value.asset, value.prompt, value.dimensions_mm, value.hole_count)
        if value.general and not value.asset and requested != "auto":
            backend, mode, auto = requested, None, False
        catalog_prop = mode == "prop" and value.prop_engine != "legacy"
        if mode == "prop":
            value.prop_engine = "catalog" if catalog_prop else "legacy"
        elif value.prop_engine is not None:
            raise HTTPException(422, "Движок предметов доступен для игровых объектов.")
        if value.variants > 1 and mode is None:
            raise HTTPException(422, "Варианты доступны для игровых ассетов.")
        route = {"requested": requested, "engine": backend, "mode": mode, "automatic": auto}
        kit = mode == "character" and value.character_engine != "legacy"
        if mode == "character":
            value.character_engine = "kit" if kit else "legacy"
        elif value.character_engine is not None:
            raise HTTPException(422, "Движок персонажа доступен только для персонажей.")
        if (auto and value.variants == 1 and not value.revision_of and backend == "openscad" and reference is None and not value.features
                and value.min_wall_mm is None and not value.hole_diameters_mm):
            plate = plate_from_dimensions(value.prompt, value.dimensions_mm, value.hole_count, value.hole_diameter_mm)
            if plate:
                return await run_in_threadpool(enqueue_template, value.project_id, plate, PLATE_ID,
                                               route=route, prompt=value.prompt)
        if mode and not selected_project:
            raise HTTPException(422, "Выберите проект для сохранения GLB и Blender.")
        if mode and value.dimensions_mm:
            value.features = [*value.features, "Requested XYZ millimeters: " + str(value.dimensions_mm)]
        capabilities = await run_in_threadpool(scene_capabilities)
        if kit:
            value.body_base = value.body_base or worker.router.cfg.default_body
            if value.body_base == "makehuman" and not capabilities["cc0_body"]:
                raise HTTPException(503, "Не настроено на этой машине: нужны проверенные файлы CC0 MakeHuman.")
        elif value.body_base is not None:
            raise HTTPException(422, "Выбор основы доступен в конструкторе персонажа.")
        if not capabilities["image_available"] and not kit and not catalog_prop:
            raise HTTPException(503, f"Требуется локальный Docker-образ {SCENE_IMAGE}")
        if reference is not None and not capabilities["vision"]:
            raise HTTPException(503, "Для анализа референса требуется установленная локальная роль vision.")
        if (kit or catalog_prop) and not capabilities["asset_image"]:
            raise HTTPException(503, f"Для конструктора требуется образ {ASSET_IMAGE}.")
        if mode and not (kit or catalog_prop) and (not capabilities["asset_image"] or not capabilities["asset_model"]):
            raise HTTPException(503, f"Для GLB требуется образ {ASSET_IMAGE} и локальная модель fast или coder.")
        if not mode and (not capabilities["coder"] or backend == "blender" and not capabilities["critic"]):
            raise HTTPException(503, "Нужны роли Ollama coder, heavy для Blender и vision для фото")
        value.backend, value.asset = backend, mode
        options = value.model_dump(exclude={"project_id", "chat_id", "prompt", "reference", "mime", "edit_character"})
        if value.edit_character:
            if not kit or not value.revision_of or reference or value.variants != 1:
                raise HTTPException(422, "Выберите одну готовую версию персонажа.")
            try:
                parent = json.loads(media.read_artifact(value.revision_of, "scene-report.json", 8_000_000))
                if parent.get("provider") != "blender-kit":
                    raise ValueError("У версии отсутствует анкета конструктора.")
                options["edited_spec"] = edit_sheet(parent["spec"], value.prompt)
            except (KeyError, OSError, ValueError, ToolError) as exc:
                raise HTTPException(422, "Ошибка правки анкеты: " + str(exc)) from exc
        options.update(has_reference=reference is not None, route=route, prop_catalog=catalog_prop)
        if selected_project:
            options["windows_path"] = selected_project["windows_path"]
        if mode and not value.edit_character and (value.variants > 1 or value.asset_style):
            ids = worker.enqueue_many(value.project_id, "scene",
                                      candidate_jobs(value.prompt, options, reference, value.variants))
            return {"id": ids[0], "ids": ids}
        return {"id": worker.enqueue(value.prompt, "", value.project_id, "scene", options, reference)}

    @routes.post("/images/compose")
    def compose_image(value: ComposeImageInput):
        project(value.project_id)
        try:
            return media.compose(value)
        except ArtReviewUnavailable as error:
            return JSONResponse({"code": "review_unavailable", "detail": str(error)}, status_code=503)
        except ArtReviewDenied as error:
            return JSONResponse({"code": "content_review", "detail": str(error)}, status_code=403)
        except ImageModeError as error:
            return JSONResponse({"code": "image_mode", "detail": str(error)}, status_code=422)
        except PermissionError as error:
            raise HTTPException(403, str(error)) from error
        except LookupError as error:
            raise HTTPException(503, str(error)) from error
        except AgentOSError as error:
            raise HTTPException(503, "Ollama недоступна. Введите запрос вручную.") from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @routes.post("/images/tasks", status_code=201)
    async def enqueue_image(request: Request):
        return await generate_image(request, legacy=True)

    @routes.post("/images/generate", status_code=201)
    async def generate_panel_image(request: Request):
        return await generate_image(request, legacy=False)

    async def generate_image(request: Request, *, legacy):
        from starlette.concurrency import run_in_threadpool

        value, reference = await media_input(request, ImageInput)
        selected_project = project(value.project_id)
        if not legacy:
            value.mature_mode = None
        adapter = None
        try:
            adapter = await run_in_threadpool(media.image_provider, value.model_dump(), selected_project, reference)
            media.check_art(value.prompt, value.project_id, adapter, reference is not None)

            validate_art_content(value.description + "\n" + value.prompt, has_reference=reference is not None)
            validate_mature_mode(value.description + "\n" + value.prompt, value.mature_mode)
            if isinstance(adapter, ComfyUIProvider):
                value.prompt, value.description, value.options = await run_in_threadpool(
                    media.prepare_comfy, value.prompt, value.description, value.options, adapter, value.project_id, value.mature_mode,
                    legacy=legacy)
                media.check_art(value.prompt, value.project_id, adapter, reference is not None)
            elif not value.prompt.strip():
                raise ValueError("Введите запрос изображения")
            elif hasattr(adapter, "generate_job"):
                value.options = await run_in_threadpool(adapter.validate, value.options)
            elif value.options:
                raise ValueError("Адаптер не поддерживает параметры workflow")
        except AgentOSError as error:
            raise HTTPException(503, "Ollama недоступна. Введите запрос на английском вручную.") from error
        except LookupError as error:
            return JSONResponse({"code": "image_provider" if adapter is None else "image_prepare",
                                 "detail": str(error)}, status_code=503)
        except ArtReviewUnavailable as error:
            return JSONResponse({"code": "review_unavailable", "detail": str(error)}, status_code=503)
        except ArtReviewDenied as error:
            return JSONResponse({"code": "content_review", "detail": str(error)}, status_code=403)
        except ImageModeError as error:
            return JSONResponse({"code": "image_mode", "detail": str(error)}, status_code=422)
        except PermissionError as error:
            raise HTTPException(403, str(error)) from error
        except (ValueError, TypeError) as error:
            raise HTTPException(422, str(error)) from error
        snapshot = {"panel_generation": not legacy, "destination": adapter.destination}
        if legacy:
            snapshot["mode_snapshot"] = value.mature_mode is not None
        excluded = {"prompt", "project_id", "reference", "mime"}
        if not legacy:
            excluded.update({"adult_fictional", "mature_mode"})
            if not adapter.external:
                excluded.add("confirmed")
        if selected_project and not legacy:
            snapshot["windows_path"] = selected_project["windows_path"]
        if value.series == 1:
            options = value.model_dump(exclude=excluded)
            return {"id": worker.enqueue(value.prompt, "", value.project_id, "image", {**options, **snapshot}, reference)}
        if "seed" not in value.options:
            raise HTTPException(422, "Серия поддерживается только для провайдера с seed (ComfyUI)")
        series_id, base, ids = uuid.uuid4().hex, int(value.options["seed"]), []
        for index in range(value.series):
            frame = value.model_copy(deep=True)
            frame.options = {**value.options, "seed": (base + index) % (2**53)}
            frame_options = {"series_id": series_id, "series_index": index, "series_size": value.series}
            options = frame.model_dump(exclude=excluded)
            options.update(frame_options, **snapshot)
            ids.append(worker.enqueue(frame.prompt, "", frame.project_id, "image", options, reference))
        return {"id": ids[0], "ids": ids, "series_id": series_id}

    @routes.post("/images/series/{series_id}/cancel")
    def cancel_series(series_id: str):
        """Отменить все ещё не завершённые кадры серии."""
        with worker.store.connection() as db:
            rows = db.execute("SELECT tasks.id FROM tasks JOIN panel_jobs ON panel_jobs.task_id=tasks.id "
                              "WHERE json_extract(panel_jobs.options,'$.series_id')=? AND tasks.status IN "
                              "('queued','running','awaiting_approval')", (series_id,)).fetchall()
        for row in rows:
            worker.cancel(row["id"])
        return {"cancelled": [row["id"] for row in rows]}

    @routes.get("/images/prompts")
    def prompt_history(project_id: str | None = None, limit: int = Query(20, ge=1, le=100)):
        """T19.10: история запросов изображений проекта."""
        project(project_id)
        return {"project_id": project_id, "prompts": media.prompt_history(project_id, limit)}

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

    @routes.post("/scene/tasks/{task_id}/archive")
    def archive_scene(task_id: str, project_id: str, archived: bool = True):
        project(project_id)
        with worker.store.connection() as db:
            update = db.execute("""UPDATE tasks SET archived=? WHERE id=? AND project_id=?
                AND kind='scene' AND status='done'""", (archived, task_id, project_id))
            if not update.rowcount:
                raise HTTPException(404, "Версия отсутствует в выбранном проекте")
            worker.store._event(db, task_id, "scene_archive", {"archived":archived})
        return {"archived":archived}

    @routes.get("/images/gallery")
    def active_gallery(project_id: str | None = None, limit: int = Query(24, ge=1, le=100)):
        project(project_id)
        with worker.store.connection() as db:
            rows = db.execute("""SELECT t.id,t.request,t.status,t.created,t.project_id,t.kind
                FROM tasks t WHERE t.kind='image' AND t.archived=0 AND t.project_id IS ?
                AND NOT EXISTS (SELECT 1 FROM image_trash WHERE task_id=t.id)
                AND (t.status IN ('queued','running','awaiting_approval','cancel_requested','pause_requested') OR EXISTS (SELECT 1 FROM json_each(
                    (SELECT payload FROM events WHERE task_id=t.id AND component='media_result'
                     ORDER BY sequence DESC LIMIT 1), '$.files') WHERE value='image.png'))
                ORDER BY t.created DESC,t.rowid DESC""", (project_id,))
            items = []
            for row in rows:
                active = row["status"] in {"queued", "running", "awaiting_approval", "cancel_requested", "pause_requested"}
                available = row["status"] == "done" and media.trash.exists(row["id"])
                if active or available or media.can_retry_image(row["id"]):
                    items.append(dict(row))
                    if len(items) == limit:
                        break
        return items

    @routes.get("/images/trash")
    def list_trash(project_id: str | None = None):
        selected = project(project_id)
        if selected:
            try:
                with media.managed.directory(selected["windows_path"], "img", trash=True, create=True):
                    pass
            except (OSError, ProjectPathError) as error:
                raise HTTPException(409, "Папка корзины Windows недоступна") from error
        return media.trash.list(project_id)

    @routes.get("/images/trash/{task_id}/thumbnail")
    def trash_thumbnail(task_id: str):
        try:
            content = media.trash.thumbnail(task_id, media.result_limit)
            if len(content) > media.result_limit:
                raise ValueError("Слишком большой файл")
            with Image.open(BytesIO(content), formats=["PNG"]) as image:
                image.thumbnail((240, 240))
                bitmap = BytesIO()
                image.save(bitmap, format="PNG")
        except (KeyError, OSError, ValueError, ProjectPathError) as error:
            raise HTTPException(404, "Изображение в корзине недоступно") from error
        return Response(bitmap.getvalue(), media_type="image/png",
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    @routes.post("/images/trash/{task_id}/restore")
    def restore_image(task_id: str):
        try:
            media.trash.restore(task_id)
        except KeyError as error:
            raise HTTPException(404, "Изображение в корзине не найдено") from error
        except (ValueError, OSError, ProjectPathError) as error:
            raise HTTPException(409, str(error)) from error
        return {"ok": True}

    @routes.delete("/media/{task_id}/image.png")
    def delete_image(task_id: str):
        try:
            task = worker.store.task(task_id)
            entry = media.managed.entry(task_id, "image.png") or {}
            if (task["kind"] == "image" and task["project_id"] and task["status"] == "done"
                    and media.trash.available(task_id) and not entry.get("ready")):
                target = project(task["project_id"])
                media.artifact(task_id, "image.png")
                media.publish(task, media.result(task_id), entry.get("windows_path") or target["windows_path"])
            media.trash.put(task_id)
        except KeyError as error:
            raise HTTPException(404, "Изображение не найдено") from error
        except (OSError, ProjectPathError, MediaSaveError) as error:
            raise HTTPException(409, "Не удалось переместить файл. Проверьте диск и повторите.") from error
        return {"ok": True}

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

    @routes.post("/media/{task_id}/save")
    def save_image(task_id: str, value: SaveImage, purpose: Literal["personal", "sale"] = "personal"):
        if value.filename.rsplit(".", 1)[1] != value.artifact.rsplit(".", 1)[1]:
            raise HTTPException(422, "Расширение имени должно совпадать с типом результата")
        limit = media.result_limit if value.artifact == "image.png" else EXPORT_LIMIT
        try:
            task = media.artifact(task_id, value.artifact)
            target = project(task["project_id"])
            if task["kind"] == "scene" and purpose == "sale" and (reason := media.sale_restriction(task_id)):
                raise HTTPException(403, reason)
            if not target or target["mode_sync"] != "mirror":
                raise HTTPException(409, "Сохранение доступно в связанном проекте mirror")
            workspace = Workspace(worker.projects.workspace_path(target))
            with media.workspace(task_id).open_file(value.artifact, "rb") as source:
                data = source.read(limit + 1)
            if len(data) > limit:
                raise HTTPException(413, "Файл результата превышает лимит")
            with worker.store.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                busy = db.execute("""SELECT 1 FROM tasks WHERE project_id=? AND status IN
                                  ('running','awaiting_approval','cancel_requested','pause_requested')
                                  LIMIT 1""", (task["project_id"],)).fetchone()
                if busy:
                    raise HTTPException(409, "Дождитесь завершения активной задачи проекта")
                with workspace.open_file(value.filename, "xb") as destination:
                    destination.write(data)
        except KeyError as error:
            raise HTTPException(404, "Изображение или проект не найдены") from error
        except (ToolError, OSError, ValueError) as error:
            raise HTTPException(409, "Не удалось создать файл. Проверьте имя и рабочую папку") from error
        return {"filename": value.filename}

    return routes
