"""Контракт видео-выхода ComfyUI (Wan 2.2 TI2V-5B) поверх локального транспорта.

Транспорт, проверка адреса, разбор JSON и отмена конкретного `prompt_id`
переиспользуются из :mod:`agentos.comfyui`. Здесь описан граф
TI2V-5B и приём видеофайла: у изображений и видео разные узлы
сохранения и разные выходы истории.

Данные человека попадают только в значения входов фиксированных узлов.
"""

from __future__ import annotations

import re
import secrets
import time
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field

from ...studios.image.comfyui import ComfyUIProvider, ImageCancelled

PREFIX = re.compile(r"agentos_video_[0-9a-f]{24}")
VIDEO_SUFFIXES = ("mp4", "webm")


class VideoOptions(BaseModel):
    """Параметры Wan 2.2 TI2V-5B, поддерживаемые графом."""

    model_config = ConfigDict(extra="forbid")
    diffusion_model: str = Field(default="wan2.2_ti2v_5B_fp16.safetensors", min_length=1, max_length=200)
    text_encoder: str = Field(default="umt5_xxl_fp8_e4m3fn_scaled.safetensors", min_length=1, max_length=200)
    vae: str = Field(default="wan2.2_vae.safetensors", min_length=1, max_length=200)
    width: int = Field(default=704, ge=256, le=1280, multiple_of=16)
    height: int = Field(default=1280, ge=256, le=1280, multiple_of=16)
    frames: int = Field(default=121, ge=9, le=241)
    fps: int = Field(default=24, ge=1, le=60)
    steps: int = Field(default=30, ge=1, le=80)
    cfg: float = Field(default=5.0, ge=1.0, le=30.0)
    sampler: str = Field(default="uni_pc", min_length=1, max_length=80)
    scheduler: str = Field(default="simple", min_length=1, max_length=80)
    shift: float = Field(default=8.0, ge=1.0, le=20.0)
    seed: int = Field(default_factory=lambda: secrets.randbelow(2**53), ge=0, le=2**53 - 1)


class VideoClip(BaseModel):
    """Принятый клип: байты сохраняет вызывающий код, здесь — происхождение и параметры."""

    model_config = ConfigDict(extra="forbid")
    filename: str
    prompt_id: str
    seed: int
    width: int
    height: int
    frames: int
    fps: int
    steps: int
    synthetic: bool = False


class WanSubmissionUnknown(RuntimeError):
    """ComfyUI мог принять граф, поэтому его нельзя отправить повторно."""


class WanBackendOffline(LookupError):
    """ComfyUI не ответил до отправки графа."""


class WanReferenceError(RuntimeError):
    """ComfyUI не подтвердил первый кадр."""


class WanVideoProvider:
    """Текст-в-видео на локальном ComfyUI. Генерация одного клипа за вызов."""

    name = "ComfyUI · Wan 2.2 TI2V-5B"

    def __init__(self, cfg, *, transport=None, poll_s: float = 1.0):
        self.transport = ComfyUIProvider(cfg, transport=transport, poll_s=poll_s)
        self.timeout_s = cfg.timeout_s
        self.poll_s = poll_s
        self.max_result = getattr(cfg, "max_result_mb", 16) * 1_000_000

    # ---------- проверка окружения ----------

    def capabilities(self, *, include_graph=False) -> dict:
        """Какие веса и семплеры реально видит ComfyUI."""
        try:
            with self.transport.client() as client:
                stats = self.transport.json(client, "GET", "/system_stats")
                if not isinstance(stats.get("system"), dict):
                    raise TypeError("Нет данных системы ComfyUI")
                names = {"UNETLoader", "CLIPLoader", "VAELoader", "KSampler", "SaveVideo"}
                if include_graph:
                    names.update(node["class_type"] for node in self.workflow("", "", VideoOptions(), "").values())
                metadata = {}
                for name in sorted(names | ({"LoadImage"} if include_graph else set())):
                    try:
                        metadata.update(self.transport.json(client, "GET", "/object_info/" + name))
                    except (httpx.HTTPError, RuntimeError, ValueError):
                        continue
            return {
                "online": True,
                "diffusion_models": _names(metadata, "UNETLoader", "unet_name"),
                "text_encoders": _names(metadata, "CLIPLoader", "clip_name"),
                "vaes": _names(metadata, "VAELoader", "vae_name"),
                "samplers": _names(metadata, "KSampler", "sampler_name"),
                "save_video": "SaveVideo" in metadata,
                "weights_known": {"UNETLoader", "CLIPLoader", "VAELoader"} <= metadata.keys(),
                "missing_nodes": sorted(names - metadata.keys()),
                "i2v": self.supports_reference(metadata),
                "version": str(stats.get("system", {}).get("comfyui_version", ""))[:32],
                "message": "",
            }
        except (httpx.HTTPError, RuntimeError, ValueError, KeyError, TypeError, IndexError):
            return {"online": False, "diffusion_models": [], "text_encoders": [], "vaes": [],
                    "samplers": [], "save_video": False, "version": "",
                    "message": "ComfyUI недоступен или не поддерживает узлы видео Wan"}

    def validate(self, options: VideoOptions) -> VideoOptions:
        """Отказать до отправки, если весов или узлов нет."""
        capabilities = self.capabilities()
        if not capabilities["online"]:
            raise WanBackendOffline("ComfyUI недоступен до отправки графа")
        missing = [
            name for name, pool in (
                (options.diffusion_model, capabilities["diffusion_models"]),
                (options.text_encoder, capabilities["text_encoders"]),
                (options.vae, capabilities["vaes"]),
            ) if name not in pool
        ]
        if missing:
            raise ValueError("В ComfyUI отсутствуют веса: " + ", ".join(missing))
        if not capabilities["save_video"]:
            raise ValueError("В ComfyUI нет узла SaveVideo: обновите сборку")
        if options.sampler not in capabilities["samplers"]:
            raise ValueError("Выбранный sampler отсутствует в ComfyUI")
        return options

    # ---------- граф ----------

    @staticmethod
    def workflow(prompt: str, negative: str, options: VideoOptions, prefix: str, first_frame: str = "") -> dict:
        """Фиксированный граф TI2V-5B: тот же состав узлов, что в локальном шаблоне."""
        graph = {
            "37": {"class_type": "UNETLoader", "inputs": {
                "unet_name": options.diffusion_model, "weight_dtype": "default"}},
            "38": {"class_type": "CLIPLoader", "inputs": {
                "clip_name": options.text_encoder, "type": "wan", "device": "default"}},
            "39": {"class_type": "VAELoader", "inputs": {"vae_name": options.vae}},
            "48": {"class_type": "ModelSamplingSD3", "inputs": {
                "shift": options.shift, "model": ["37", 0]}},
            "6": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["38", 0]}},
            "7": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["38", 0]}},
            "55": {"class_type": "Wan22ImageToVideoLatent", "inputs": {
                "width": options.width, "height": options.height,
                "length": options.frames, "batch_size": 1, "vae": ["39", 0]}},
            "3": {"class_type": "KSampler", "inputs": {
                "seed": options.seed, "steps": options.steps, "cfg": options.cfg,
                "sampler_name": options.sampler, "scheduler": options.scheduler, "denoise": 1.0,
                "model": ["48", 0], "positive": ["6", 0], "negative": ["7", 0],
                "latent_image": ["55", 0]}},
            "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["39", 0]}},
            "57": {"class_type": "CreateVideo", "inputs": {"fps": options.fps, "images": ["8", 0]}},
            "58": {"class_type": "SaveVideo", "inputs": {
                "filename_prefix": prefix, "format": "auto", "codec": "auto", "video": ["57", 0]}},
        }
        if first_frame:
            graph["59"] = {"class_type": "LoadImage", "inputs": {"image": first_frame}}
            graph["55"]["inputs"]["start_image"] = ["59", 0]
        return graph

    @staticmethod
    def supports_reference(metadata):
        latent = metadata.get("Wan22ImageToVideoLatent", {}).get("input", {}).get("optional", {})
        return "LoadImage" in metadata and "start_image" in latent

    def upload_reference(self, client, prefix, reference):
        name = prefix + ".png"
        try:
            metadata = {}
            for node in ("LoadImage", "Wan22ImageToVideoLatent"):
                metadata.update(self.transport.json(client, "GET", "/object_info/" + node))
            if not self.supports_reference(metadata):
                raise WanReferenceError("ComfyUI не поддерживает LoadImage → start_image.")
            response = client.post("/upload/image", files={"image": (name, reference, "image/png")},
                                   data={"type": "input", "overwrite": "false"})
            response.raise_for_status()
            saved = response.json()
            if (saved.get("name"), saved.get("type"), saved.get("subfolder", "")) != (name, "input", ""):
                raise WanReferenceError("ComfyUI не подтвердил имя загруженного первого кадра.")
        except WanReferenceError:
            raise
        except (httpx.HTTPError, RuntimeError, ValueError, TypeError, AttributeError) as error:
            raise WanReferenceError("ComfyUI не принял PNG первого кадра через /upload/image.") from error
        return name

    @staticmethod
    def save_node(graph: dict) -> str:
        return next(key for key, node in graph.items() if node["class_type"] == "SaveVideo")

    # ---------- приём результата ----------

    def completed_clip(self, client, history: dict, save: str, prefix: str):
        """Забрать файл ровно того задания, которое отправляли."""
        status = history.get("status", {})
        if status.get("status_str") == "error":
            for message in status.get("messages", []):
                if not isinstance(message, (list, tuple)) or len(message) != 2:
                    continue
                event, info = message
                if event != "execution_error" or not isinstance(info, dict):
                    continue
                detail = f'{info.get("exception_type", "")} {info.get("exception_message", "")}'
                if re.search(r"out of memory|outofmemory|cuda oom", detail, re.IGNORECASE):
                    raise RuntimeError("ComfyUI: CUDA out of memory")
                node = info.get("node_type")
                if isinstance(node, str) and re.fullmatch(r"[A-Za-z0-9_]{1,60}", node):
                    raise RuntimeError(f"ComfyUI: ошибка узла {node}")
            raise RuntimeError("ComfyUI сообщил ошибку генерации видео")
        if not status.get("completed"):
            return None
        outputs = history.get("outputs", {}).get(save, {})
        # SaveVideo V3 возвращает UI-результат PreviewVideo в поле images.
        files = outputs.get("videos") or outputs.get("gifs") or outputs.get("images") or []
        if not files:
            raise RuntimeError("ComfyUI завершил задание без видеофайла")
        item = files[0]
        filename = item.get("filename", "")
        suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if (not re.fullmatch(re.escape(prefix) + r"_\d+_?\.(?:" + "|".join(VIDEO_SUFFIXES) + r")", filename)
                or item.get("subfolder", "") or item.get("type") != "output"
                or suffix not in VIDEO_SUFFIXES):
            raise ValueError("ComfyUI вернул недопустимый путь видеофайла")
        with client.stream("GET", "/view", params={
            "filename": filename, "subfolder": "", "type": "output",
        }) as response:
            response.raise_for_status()
            data = bytearray()
            for block in response.iter_bytes(chunk_size=65_536):
                if len(data) + len(block) > self.max_result:
                    raise ValueError("Видеофайл ComfyUI превышает comfyui.max_result_mb")
                data.extend(block)
        return bytes(data), filename

    def wait_for_clip(self, client, identifier: str, save: str, prefix: str, cancel, emit):
        """Дождаться клипа, сверяя очередь и историю вместо повторной отправки."""
        deadline = time.monotonic() + self.timeout_s
        while True:
            if cancel.is_set() or time.monotonic() >= deadline:
                try:
                    mode = self.transport.cancel(client, identifier)
                except (httpx.HTTPError, RuntimeError, ValueError):
                    mode = "unknown"
                emit("comfy_cancel", {"prompt_id": identifier, "mode": mode})
                if cancel.is_set():
                    raise ImageCancelled()
                raise TimeoutError("Истёк лимит генерации видео ComfyUI")
            history = self.transport.json(client, "GET", f"/history/{identifier}").get(identifier)
            if not history:
                queue = self.transport.json(client, "GET", "/queue")
                known = any(len(item) > 1 and item[1] == identifier
                            for key in ("queue_running", "queue_pending")
                            for item in queue.get(key, []))
                if not known:
                    history = self.transport.json(client, "GET", f"/history/{identifier}").get(identifier)
                    if not history:
                        raise RuntimeError(
                            "Задание исчезло из истории и очереди ComfyUI: повтор не отправляется"
                        )
            if history:
                clip = self.completed_clip(client, history, save, prefix)
                if clip is not None:
                    return clip
            cancel.wait(self.poll_s)

    def generate_clip(self, prompt: str, negative: str, options: VideoOptions, cancel, emit, *, reference=None):
        """Отправить один граф и вернуть байты клипа, его имя, prompt_id и сам граф."""
        selected = self.validate(VideoOptions.model_validate(options))
        prefix = "agentos_video_" + secrets.token_hex(12)
        client_id = secrets.token_hex(16)
        with self.transport.client() as client:
            if cancel.is_set():
                raise ImageCancelled()
            first_frame = self.upload_reference(client, prefix, reference) if reference is not None else ""
            graph = self.workflow(prompt, negative, selected, prefix, first_frame)
            save = self.save_node(graph)
            info = self.transport.json(client, "GET", "/object_info/SaveVideo")
            format_spec = info.get("SaveVideo", {}).get("input", {}).get("required", {}).get("format", [])
            if format_spec and format_spec[0] == "COMFY_DYNAMICCOMBO_V3":
                inputs = graph[save]["inputs"]
                inputs["format.codec"] = inputs.pop("codec")
            if cancel.is_set():
                raise ImageCancelled()
            # Запрос не повторяется после неоднозначного HTTP-результата.
            emit("wan_dispatch", {"prefix": prefix})
            try:
                result = self.transport.json(
                    client, "POST", "/prompt", json={"prompt": graph, "client_id": client_id},
                )
                identifier = str(UUID(result["prompt_id"]))
            except (httpx.HTTPError, RuntimeError, ValueError, KeyError, TypeError, AttributeError) as error:
                identifier = self.find_submission(client, client_id, graph)
                if identifier is None:
                    raise WanSubmissionUnknown("Отправка Wan не подтверждена. Повторный POST не выполнен.") from error
            emit("comfy_submission", {"prompt_id": identifier})
            data, filename = self.wait_for_clip(client, identifier, save, prefix, cancel, emit)
        clip = VideoClip(filename=filename, prompt_id=identifier, seed=selected.seed,
                         width=selected.width, height=selected.height, frames=selected.frames,
                         fps=selected.fps, steps=selected.steps)
        return data, clip, graph

    def find_submission(self, client, client_id, graph):
        """Искать только граф текущего запроса по его идентификатору клиента."""
        matches = set()
        for route in ("/queue", "/history?max_items=20"):
            try:
                result = self.transport.json(client, "GET", route)
                rows = (result.get("queue_running", []) + result.get("queue_pending", []) if route == "/queue"
                        else [item.get("prompt") for item in result.values() if isinstance(item, dict)])
                for row in rows:
                    if (isinstance(row, list) and len(row) >= 4 and row[2] == graph
                            and isinstance(row[3], dict) and row[3].get("client_id") == client_id):
                        matches.add(str(UUID(row[1])))
            except (httpx.HTTPError, RuntimeError, ValueError, TypeError, AttributeError):
                continue
        return next(iter(matches)) if len(matches) == 1 else None


def _names(info: dict, node: str, field: str) -> list[str]:
    spec = info.get(node, {}).get("input", {}).get("required", {}).get(field, [])
    values = spec[0] if spec else []
    if not isinstance(values, list):
        return []
    return [value for value in values if isinstance(value, str)]
