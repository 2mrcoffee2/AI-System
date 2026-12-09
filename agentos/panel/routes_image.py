"""Image Studio: движок генерации изображений и маршруты /images/*."""

import hashlib
import json
import os
import re
import uuid
from contextlib import suppress
from io import BytesIO
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from PIL import Image

from ..core.bitmaps import decode_bitmap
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
from ..tools.base import ToolError
from ..tools.workspace import Workspace
from .media_common import (
    EXPORT_FIELDS,
    EXPORT_LIMIT,
    HISTORY_FIELDS,
    ComposeImageInput,
    ImageInput,
    MediaSaveError,
    SaveImage,
    installed_roles,
    local_ollama,
    media_input,
    route_helpers,
)


class ImageMedia:
    """Методы генерации изображений. Подмешивается в PanelMedia поверх MediaCommon."""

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

    def image_provider(self, job, project, reference):
        adapter = require_provider(
            self.providers, job["provider"], cloud_enabled=self.worker.router.cfg.cloud.enabled,
            privacy=project["privacy"] if project else "confidential",
            confirmed=job.get("confirmed", False), reference=reference,
        )
        if adapter.external and scan(job["prompt"], self.worker.router.cfg.projects.sensitive_terms):
            raise PermissionError("Проверка приватности обнаружила чувствительный текст запроса")
        return adapter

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

    def can_retry_image(self, task_id):
        saving = self.latest(task_id, "media_save") or {}
        result = self.result(task_id) or {}
        return bool(saving.get("error") and "image.png" in result.get("files", ())
                    and (self.trash.internal_exists(task_id) or self.trash.exists(task_id)))

    def image_result(self, task_id):
        result = self.result(task_id)
        if result and "image.png" in result.get("files", ()) and not self.trash.available(task_id):
            return {**result, "files": []}
        return result

def image_routes(worker, authorize):
    """Маршруты /images/*: генерация, пресеты, провайдеры, история, галерея, корзина."""
    routes = APIRouter(dependencies=[Depends(authorize)])
    media = worker.media
    project, _ = route_helpers(worker)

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
