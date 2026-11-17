"""Локальный ComfyUI с фиксированным графом и отменой конкретного prompt_id."""

from __future__ import annotations

import json
import re
import secrets
import time
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_RESULT = 16_000_000
PONY_CARD = "https://huggingface.co/AstraliteHeart/pony-diffusion-v6"


class ImageCancelled(InterruptedError):
    """Генерация отменена либо остановлена вместе с панелью."""


class ComfyOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    checkpoint: str = Field(min_length=1, max_length=200)
    workflow: Literal["basic-v1", "pony-v6-xl"] = "basic-v1"
    negative_prompt: str = Field(default="", max_length=4000)
    width: int = Field(default=512, ge=64, le=2048, multiple_of=8)
    height: int = Field(default=512, ge=64, le=2048, multiple_of=8)
    steps: int = Field(default=20, ge=1, le=80)
    sampler: str = Field(default="euler", min_length=1, max_length=80)
    seed: int = Field(default_factory=lambda: secrets.randbelow(2**53), ge=0, le=2**53-1)

    @model_validator(mode="before")
    @classmethod
    def preset(cls, values):
        if isinstance(values, dict) and values.get("workflow") == "pony-v6-xl":
            return {"width": 1024, "height": 1024, "steps": 25, "sampler": "euler_ancestral", **values}
        return values


def validate_art_request(prompt: str, adult_fictional: bool):
    """Явное подтверждение допустимого сценария вымышленных взрослых персонажей."""
    if not adult_fictional:
        raise PermissionError("Подтвердите: персонажи вымышленные совершеннолетние, интимные реальные лица не используются")
    # Это проверка явного запрещённого намерения, а не классификатор изображения.
    sexual = re.search(r"\b(?:sex|sexual|sexually|sexualized|sexy|nude|nudity|naked|porn|pornographic)\b"
                       r"|интим|обнаж|порно|секс|эрот", prompt, re.IGNORECASE)
    minor = re.search(r"\b(?:child|children|underage|minor|minors|loli|shota)\b"
                      r"|реб[её]нок|дет[ьи]|несовершеннолет|подрост", prompt, re.IGNORECASE)
    if sexual and minor:
        raise PermissionError("Сексуализация несовершеннолетних запрещена")


class ComfyUIProvider:
    name = "ComfyUI · локально"
    external = False
    key_env = None
    accepts_reference = False

    def __init__(self, cfg, *, transport=None, poll_s=0.5):
        endpoint = urlsplit(cfg.endpoint)
        if (endpoint.scheme != "http" or endpoint.hostname != "127.0.0.1"
                or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment
                or endpoint.path not in {"", "/"}):
            raise ValueError("ComfyUI требует http://127.0.0.1:<порт> без пути и учётных данных")
        if endpoint.port is not None and not 1 <= endpoint.port <= 65535:
            raise ValueError("Недопустимый порт ComfyUI")
        self.endpoint = cfg.endpoint.rstrip("/")
        self.destination = self.endpoint
        self.timeout_s = cfg.timeout_s
        self.transport = transport
        self.poll_s = poll_s

    def client(self):
        return httpx.Client(base_url=self.endpoint, trust_env=False, follow_redirects=False,
                            timeout=3, transport=self.transport)

    @staticmethod
    def json(client, method, path, **kwargs):
        with client.stream(method, path, **kwargs) as response:
            if not 200 <= response.status_code < 300:
                raise RuntimeError(f"ComfyUI HTTP {response.status_code}. Проверьте локальный backend.")
            data = bytearray()
            for block in response.iter_bytes(chunk_size=65_536):
                if len(data) + len(block) > 2_000_000:
                    raise ValueError("Ответ ComfyUI превышает лимит")
                data.extend(block)
        result = json.loads(data)
        if not isinstance(result, dict):
            raise TypeError("ComfyUI вернул неверный JSON-контракт")
        return result

    def capabilities(self):
        try:
            with self.client() as client:
                stats = self.json(client, "GET", "/system_stats")
                checkpoints = self.json(client, "GET", "/object_info/CheckpointLoaderSimple")
                sampler = self.json(client, "GET", "/object_info/KSampler")
                names = checkpoints["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"][0]
                samplers = sampler["KSampler"]["input"]["required"]["sampler_name"][0]
                pony = any("ponydiffusionv6" in re.sub(r"[^a-z0-9]", "", name.casefold())
                           for name in names if isinstance(name, str))
                pony_nodes = False
                if pony:
                    try:
                        pony_nodes = "CLIPSetLastLayer" in self.json(client, "GET", "/object_info/CLIPSetLastLayer")
                    except (ValueError, RuntimeError):
                        pass
            if not isinstance(names, list) or not isinstance(samplers, list):
                raise TypeError("Неизвестный контракт nodes")
            return {"online": True, "checkpoints": [name for name in names if isinstance(name, str)],
                    "samplers": [name for name in samplers if isinstance(name, str)],
                    "version": str(stats.get("system", {}).get("comfyui_version", ""))[:32],
                    "workflow": "basic-v1", "parameters": list(ComfyOptions.model_fields),
                       "workflows": ["basic-v1"] + (["pony-v6-xl"] if pony_nodes else []),
                       "pony_model_card": PONY_CARD,
                       "license_notice": "Прочитайте model card и LICENSE установленного checkpoint. Условия автора не заменяются метаданными зеркала.",
                       "message": "" if names else "ComfyUI отвечает, но checkpoints отсутствуют. Установите файл вручную в ComfyUI/models/checkpoints и обновите список."}
        except (httpx.HTTPError, RuntimeError, ValueError, KeyError, TypeError, AttributeError, IndexError):
            return {"online": False, "checkpoints": [], "samplers": [],
                    "message": "ComfyUI недоступен или не поддерживает базовые nodes"}

    def available(self):
        status = self.capabilities()
        return status["online"] and bool(status["checkpoints"])

    def validate(self, options):
        selected = ComfyOptions.model_validate(options)
        capabilities = self.capabilities()
        if not capabilities["online"]:
            raise LookupError("Запустите ComfyUI на 127.0.0.1:8188")
        if selected.checkpoint not in capabilities["checkpoints"]:
            raise ValueError("Checkpoint отсутствует. Установите файл вручную в ComfyUI/models/checkpoints и обновите список")
        if selected.workflow == "pony-v6-xl" and (
                "pony-v6-xl" not in capabilities["workflows"]
                or "ponydiffusionv6" not in re.sub(r"[^a-z0-9]", "", selected.checkpoint.casefold())):
            raise ValueError("Pony V6 XL и CLIPSetLastLayer должны быть доступны в ComfyUI")
        if selected.sampler not in capabilities["samplers"]:
            raise ValueError("Выбранный sampler отсутствует в ComfyUI")
        return selected.model_dump()

    @staticmethod
    def workflow(prompt, options, prefix):
        graph = {
            "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": options.checkpoint}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"text": options.negative_prompt, "clip": ["1", 1]}},
            "4": {"class_type": "EmptyLatentImage", "inputs": {
                "width": options.width, "height": options.height, "batch_size": 1}},
            "5": {"class_type": "KSampler", "inputs": {
                "seed": options.seed, "steps": options.steps, "cfg": 7.0,
                "sampler_name": options.sampler, "scheduler": "normal", "denoise": 1.0,
                "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0]}},
            "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
            "7": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": prefix}},
        }
        if options.workflow == "pony-v6-xl":
            graph["8"] = {"class_type": "CLIPSetLastLayer", "inputs": {"clip": ["1", 1], "stop_at_clip_layer": -2}}
            graph["2"]["inputs"]["clip"] = ["8", 0]
            graph["3"]["inputs"]["clip"] = ["8", 0]
        return graph

    def cancel(self, client, identifier):
        # Современный API атомарно отменяет указанный ID. На старых серверах
        # удаляем только pending ID, глобальный interrupt затронул бы чужую работу.
        with client.stream("POST", f"/api/jobs/{identifier}/cancel", json={}) as response:
            if response.status_code not in {404, 405}:
                response.raise_for_status()
                return "targeted"
        with client.stream("POST", "/queue", json={"delete": [identifier]}) as response:
            response.raise_for_status()
        return "pending_only"

    def generate_job(self, prompt, reference, options, cancel, stopped, emit):
        if reference is not None:
            raise ValueError("basic-v1 принимает текст. Фото-референс не поддерживается")
        selected = ComfyOptions.model_validate(self.validate(options))
        prefix = "agentos_" + secrets.token_hex(12)
        with self.client() as client:
            if cancel.is_set() or stopped.is_set():
                raise ImageCancelled()
            # Запрос не повторяется после неоднозначного HTTP-результата.
            result = self.json(client, "POST", "/prompt",
                               json={"prompt": self.workflow(prompt, selected, prefix)})
            identifier = str(UUID(result["prompt_id"]))
            emit("comfy_submission", {"prompt_id": identifier})
            deadline = time.monotonic() + self.timeout_s
            while True:
                if cancel.is_set() or stopped.is_set() or time.monotonic() >= deadline:
                    try:
                        mode = self.cancel(client, identifier)
                    except (httpx.HTTPError, RuntimeError, ValueError):
                        mode = "unknown"
                    emit("comfy_cancel", {"prompt_id": identifier, "mode": mode})
                    if cancel.is_set() or stopped.is_set():
                        raise ImageCancelled()
                    raise TimeoutError("Истёк лимит генерации ComfyUI")
                history = self.json(client, "GET", f"/history/{identifier}").get(identifier)
                if history:
                    status = history.get("status", {})
                    if status.get("status_str") == "error":
                        raise RuntimeError("ComfyUI сообщил ошибку генерации")
                    images = history.get("outputs", {}).get("7", {}).get("images", [])
                    if status.get("completed") and images:
                        image = images[0]
                        filename = image.get("filename", "")
                        if (not filename.startswith(prefix) or "/" in filename or "\\" in filename
                                or image.get("subfolder", "") or image.get("type") != "output"):
                            raise ValueError("ComfyUI вернул недопустимый путь артефакта")
                        with client.stream("GET", "/view", params={
                            "filename": filename, "subfolder": "", "type": "output"}) as response:
                            response.raise_for_status()
                            data = bytearray()
                            for block in response.iter_bytes(chunk_size=65_536):
                                if len(data) + len(block) > MAX_RESULT:
                                    raise ValueError("Артефакт ComfyUI превышает 16 МБ")
                                data.extend(block)
                            return bytes(data), response.headers.get("content-type", "").split(";")[0]
                cancel.wait(self.poll_s)
