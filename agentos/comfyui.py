"""Локальный ComfyUI с фиксированным графом и отменой конкретного prompt_id."""

from __future__ import annotations

import json
import re
import secrets
import time
from contextlib import nullcontext
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .art_review import ArtReviewDenied

MAX_RESULT = 16_000_000  # значение по умолчанию; фактический лимит — comfyui.max_result_mb
PONY_CARD = "https://huggingface.co/AstraliteHeart/pony-diffusion-v6"
PONY_WORKFLOW = "sdxl-pony-v1"
CYRILLIC = re.compile(r"[\u0400-\u052f\u1c80-\u1c8f\u2de0-\u2dff\ua640-\ua69f]")
WORKFLOW_ALIASES = {"pony-v6-xl": PONY_WORKFLOW}


class ImageCancelled(InterruptedError):
    """Генерация отменена либо остановлена вместе с панелью."""


class ComfyOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    checkpoint: str = Field(min_length=1, max_length=200)
    workflow: Literal["basic-v1", "sdxl-pony-v1"] = "basic-v1"
    negative_prompt: str = Field(default="", max_length=4000)
    width: int = Field(default=512, ge=64, le=2048, multiple_of=8)
    height: int = Field(default=512, ge=64, le=2048, multiple_of=8)
    steps: int = Field(default=20, ge=1, le=80)
    sampler: str = Field(default="euler", min_length=1, max_length=80)
    cfg: float = Field(default=7.0, ge=1.0, le=30.0)
    seed: int = Field(default_factory=lambda: secrets.randbelow(2**53), ge=0, le=2**53-1)
    preset: str | None = Field(default=None, max_length=60)

    @model_validator(mode="before")
    @classmethod
    def alias(cls, values):
        if isinstance(values, dict) and isinstance(values.get("workflow"), str) \
                and values["workflow"] in WORKFLOW_ALIASES:
            return {**values, "workflow": WORKFLOW_ALIASES[values["workflow"]]}
        return values


def _normalized(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.casefold())


def find_preset(checkpoint: str, presets) -> object | None:
    """Первый автоматический пресет, чья подстрока есть в имени checkpoint; пустая подстрока — для любого."""
    name = _normalized(checkpoint)
    for preset in presets:
        if getattr(preset, "auto", True) and _normalized(preset.match) in name:
            return preset
    return None


def chosen_preset(name: str, checkpoint: str | None, presets) -> object:
    """Пресет, выбранный человеком по имени; пресет для другой модели отклоняется."""
    preset = next((item for item in presets if item.name == name), None)
    if preset is None:
        raise ValueError(f"Пресет «{name}» не найден. Доступны: " + ", ".join(item.name for item in presets))
    if isinstance(checkpoint, str) and _normalized(preset.match) not in _normalized(checkpoint):
        raise ValueError(f"Пресет «{name}» рассчитан на модель с «{preset.match}» в имени, а выбрана {checkpoint}")
    return preset


def apply_preset(options: dict, presets) -> dict:
    """Заполнить из пресета только незаданные параметры; явные значения человека сохраняются."""
    if not isinstance(options, dict):
        return options  # ComfyOptions отклонит неверный тип
    values = dict(options)
    if isinstance(values.get("workflow"), str):
        values["workflow"] = WORKFLOW_ALIASES.get(values["workflow"], values["workflow"])
    checkpoint = values.get("checkpoint")
    requested = values.get("preset")
    if isinstance(requested, str) and requested:
        preset = chosen_preset(requested, checkpoint, presets)
    else:
        preset = find_preset(checkpoint, presets) if isinstance(checkpoint, str) else None
    if preset is None:
        values.pop("preset", None)
        return values
    width, height = preset.sizes[0]
    defaults = {"workflow": preset.workflow, "width": width, "height": height, "steps": preset.steps,
                "sampler": preset.sampler, "cfg": preset.cfg, "negative_prompt": preset.negative}
    for key, value in defaults.items():
        current = values.get(key)
        if current is None or isinstance(current, str) and not current.strip():
            values[key] = value
    values["preset"] = preset.name
    return values


def prompt_with_prefix(prompt: str, preset) -> str:
    """Префикс качества и стиль пресета перед запросом (без дублирования)."""
    parts = [part for part in (getattr(preset, "prefix", ""), getattr(preset, "style", "")) if part]
    head = ", ".join(parts)
    if not head or prompt.lstrip().startswith(head):
        return prompt
    return head + ", " + prompt


SEXUAL = re.compile(r"\b(?:sex|sexual|sexually|sexualized|sexy|nude|nudity|naked|porn|pornographic|nsfw|lewd|"
                    r"topless|explicit|erotic)\b|интим|обнаж|голая|голый|порно|секс|эрот|откровенн", re.IGNORECASE)
MINOR = re.compile(r"\b(?:child|children|kid|kids|underage|minor|minors|loli|lolicon|shota|teen|teenage|preteen|"
                   r"schoolgirl|schoolboy)\b|\bреб[её]н\w*|\bдет(?:и|ей|ям|ьми|ях|ск\w*|ств\w*)\b|\bдевочк\w*|"
                   r"\bмальчик\w*|школьниц|школьник|несовершеннолет|подрост|малолет", re.IGNORECASE)
REAL_PERSON = re.compile(r"\b(?:real person|real people|celebrity|celebrities|famous|"
                         r"deepfake|my (?:girlfriend|boyfriend|wife|husband|ex|neighbou?r|coworker|colleague|classmate)|"
                         r"from (?:a|the|this|my) photo|based on (?:a|the|this|my) photo)\b|реальн\w* (?:человек|людей|девушк|женщин|парн)|"
                         r"знаменит|дипфейк|мо(?:я|ей|ю) (?:девушк|жен|бывш|соседк|коллег|однокласс)|"
                         r"мо(?:й|его|ему) (?:парн|муж|бывш|сосед|коллег|однокласс)|по фото|с фото", re.IGNORECASE)


PERSON_ROLE = re.compile(r"\b(?:actress|actor|singer|influencer)\b|актрис|актёр|актер|певиц|блогер", re.IGNORECASE)
ADULT = re.compile(r"\badult\b|совершеннолет|взросл", re.IGNORECASE)
FICTIONAL = re.compile(r"\bfictional\b|вымышлен", re.IGNORECASE)
SCHOOL_CONTEXT = re.compile(r"\b(?:high school|school uniform|school classroom)\b|школьн\w*\s+(?:форм|класс)",
                            re.IGNORECASE)


class ArtConsentRequired(PermissionError):
    """Проект ещё не подтвердил условие генерации."""


def validate_art_content(prompt: str, *, has_reference: bool = False):
    """Проверить содержание текста независимо от формы и клиента."""
    sexual = SEXUAL.search(prompt)
    if sexual and MINOR.search(prompt):
        raise ArtReviewDenied("Сексуализация несовершеннолетних запрещена")
    if sexual and SCHOOL_CONTEXT.search(prompt) and not ADULT.search(prompt):
        raise ArtReviewDenied("Не удалось уверенно проверить возраст в школьном контексте. Уточните описание.")
    if sexual and has_reference:
        raise ArtReviewDenied("С референсом нельзя исключить интимное изображение реальных людей. Уберите референс.")
    if sexual and (REAL_PERSON.search(prompt) or (PERSON_ROLE.search(prompt) and not (
            ADULT.search(prompt) and FICTIONAL.search(prompt)))):
        raise ArtReviewDenied("Интимные изображения реальных людей без согласия запрещены")


def validate_art_request(prompt: str, confirmed: bool, *, has_reference: bool = False):
    """Проверка для старого API и Telegram с прежним подтверждением проекта."""
    validate_art_content(prompt, has_reference=has_reference)
    if not confirmed:
        raise ArtConsentRequired("Подтвердите один раз для проекта: персонажи вымышленные совершеннолетние "
                              "(отметьте галочку в разделе «Изображения»)")


class ImageModeError(ValueError):
    """Параметр 18+ отсутствует или не соответствует запросу."""


def validate_mature_mode(prompt: str, mode: bool | None) -> None:
    """Проверить выбор режима отдельно от проверки возраста и личности."""
    if mode is None or not SEXUAL.search(prompt):
        return
    if not mode:
        raise ImageModeError("В запросе есть содержание 18+. Включите режим 18+ или измените запрос.")
    school = SCHOOL_CONTEXT.search(prompt)
    if not ADULT.search(prompt) or not FICTIONAL.search(prompt) or school:
        raise ArtReviewDenied("Для содержания 18+ явно укажите взрослого вымышленного персонажа без школьного контекста.")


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
        self.presets = list(getattr(cfg, "presets", []))
        self.max_result = getattr(cfg, "max_result_mb", 16) * 1_000_000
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
                clip_skip = False
                try:
                    clip_skip = "CLIPSetLastLayer" in self.json(client, "GET", "/object_info/CLIPSetLastLayer")
                except (ValueError, RuntimeError):
                    pass
            if not isinstance(names, list) or not isinstance(samplers, list):
                raise TypeError("Неизвестный контракт nodes")
            return {"online": True, "checkpoints": [name for name in names if isinstance(name, str)],
                    "samplers": [name for name in samplers if isinstance(name, str)],
                    "version": str(stats.get("system", {}).get("comfyui_version", ""))[:32],
                    "workflow": "basic-v1", "parameters": list(ComfyOptions.model_fields),
                    "workflows": ["basic-v1"] + ([PONY_WORKFLOW] if clip_skip else []),
                    "presets": [{"name": preset.name, "match": preset.match, "workflow": preset.workflow,
                                 "sizes": [list(size) for size in preset.sizes], "steps": preset.steps,
                                 "sampler": preset.sampler, "cfg": preset.cfg, "prefix": preset.prefix,
                                 "negative": preset.negative, "style": preset.style,
                                 "title": getattr(preset, "title", "") or preset.name,
                                 "auto": getattr(preset, "auto", True)}
                                for preset in self.presets
                                # Пресет pony-графа без CLIPSetLastLayer в ComfyUI не показываем.
                                if preset.workflow != PONY_WORKFLOW or clip_skip],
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
        selected = ComfyOptions.model_validate(apply_preset(options, self.presets))
        capabilities = self.capabilities()
        if not capabilities["online"]:
            raise LookupError("Запустите ComfyUI на 127.0.0.1:8188")
        if selected.checkpoint not in capabilities["checkpoints"]:
            raise ValueError("Checkpoint отсутствует. Установите файл вручную в ComfyUI/models/checkpoints и обновите список")
        if selected.workflow == PONY_WORKFLOW and PONY_WORKFLOW not in capabilities["workflows"]:
            raise ValueError("Для sdxl-pony-v1 нужен узел CLIPSetLastLayer в ComfyUI")
        if selected.sampler not in capabilities["samplers"]:
            raise ValueError("Выбранный sampler отсутствует в ComfyUI")
        return selected.model_dump()

    @staticmethod
    def workflow(prompt, options, prefix):
        """Фиксированный граф: данные человека попадают только в значения входов, узлы не добавляются."""
        if options.workflow == PONY_WORKFLOW:
            # Тот же состав, номера узлов и связи, что в evals/comfyui/pony_basic_api.json.
            return {
                "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": options.checkpoint}},
                "2": {"class_type": "CLIPSetLastLayer", "inputs": {"stop_at_clip_layer": -2, "clip": ["1", 1]}},
                "3": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
                "4": {"class_type": "CLIPTextEncode", "inputs": {"text": options.negative_prompt, "clip": ["2", 0]}},
                "5": {"class_type": "EmptyLatentImage", "inputs": {
                    "width": options.width, "height": options.height, "batch_size": 1}},
                "6": {"class_type": "KSampler", "inputs": {
                    "seed": options.seed, "steps": options.steps, "cfg": options.cfg,
                    "sampler_name": options.sampler, "scheduler": "normal", "denoise": 1.0,
                    "model": ["1", 0], "positive": ["3", 0], "negative": ["4", 0], "latent_image": ["5", 0]}},
                "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["1", 2]}},
                "8": {"class_type": "SaveImage", "inputs": {"filename_prefix": prefix, "images": ["7", 0]}},
            }
        return {
            "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": options.checkpoint}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"text": options.negative_prompt, "clip": ["1", 1]}},
            "4": {"class_type": "EmptyLatentImage", "inputs": {
                "width": options.width, "height": options.height, "batch_size": 1}},
            "5": {"class_type": "KSampler", "inputs": {
                "seed": options.seed, "steps": options.steps, "cfg": options.cfg,
                "sampler_name": options.sampler, "scheduler": "normal", "denoise": 1.0,
                "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0]}},
            "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
            "7": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": prefix}},
        }

    @staticmethod
    def save_node(graph) -> str:
        return next(key for key, node in graph.items() if node["class_type"] == "SaveImage")

    def progress_listener(self, client_id, on_event):
        """Прогресс по WebSocket; при подставном транспорте (тесты) — без сети."""
        if self.transport is not None:
            return nullcontext()
        from .comfy_ws import ProgressListener

        return ProgressListener(self.endpoint, client_id, on_event)

    def free(self) -> bool:
        """Попросить ComfyUI выгрузить модели и освободить видеопамять после кадра."""
        try:
            with self.client() as client:
                response = client.post("/free", json={"unload_models": True, "free_memory": True})
                return response.status_code < 400
        except httpx.HTTPError:
            return False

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

    def completed_frame(self, client, history, *, save=None, prefix=None):
        status = history.get("status", {})
        if status.get("status_str") == "error":
            raise RuntimeError("ComfyUI сообщил ошибку генерации")
        if not status.get("completed"):
            return None
        if save is None:
            # Для восстановления берём имя из графа именно этого задания ComfyUI.
            graph = history["prompt"][2]
            saves = [key for key, node in graph.items() if node.get("class_type") == "SaveImage"]
            if len(saves) != 1:
                raise ValueError("В истории ComfyUI нет единственного узла сохранения")
            save = saves[0]
            prefix = graph[save]["inputs"]["filename_prefix"]
            if not re.fullmatch(r"agentos_[0-9a-f]{24}", prefix):
                raise ValueError("История ComfyUI не содержит префикс кадра AgentOS")
        images = history.get("outputs", {}).get(save, {}).get("images", [])
        if not images:
            raise RuntimeError("ComfyUI завершил задание без PNG")
        image = images[0]
        filename = image.get("filename", "")
        if (not re.fullmatch(re.escape(prefix) + r"_\d+_\.png", filename)
                or image.get("subfolder", "") or image.get("type") != "output"):
            raise ValueError("ComfyUI вернул недопустимый путь артефакта")
        with client.stream("GET", "/view", params={"filename": filename, "subfolder": "", "type": "output"}) as response:
            response.raise_for_status()
            data = bytearray()
            for block in response.iter_bytes(chunk_size=65_536):
                if len(data) + len(block) > self.max_result:
                    raise ValueError("Артефакт ComfyUI превышает comfyui.max_result_mb")
                data.extend(block)
            return bytes(data), response.headers.get("content-type", "").split(";")[0]

    def resume_job(self, identifier, cancel, stopped, emit):
        """Забрать кадр ранее отправленного задания, сохранив его prompt_id."""
        identifier = str(UUID(identifier))
        with self.client() as client:
            return self.wait_for_frame(client, identifier, cancel, stopped, emit)

    def wait_for_frame(self, client, identifier, cancel, stopped, emit, *, save=None, prefix=None):
        deadline = time.monotonic() + self.timeout_s
        while True:
            if stopped.is_set() and not cancel.is_set():
                raise ImageCancelled()
            if cancel.is_set() or time.monotonic() >= deadline:
                try:
                    mode = self.cancel(client, identifier)
                except (httpx.HTTPError, RuntimeError, ValueError):
                    mode = "unknown"
                emit("comfy_cancel", {"prompt_id": identifier, "mode": mode})
                if cancel.is_set():
                    raise ImageCancelled()
                raise TimeoutError("Истёк лимит генерации ComfyUI")
            history = self.json(client, "GET", f"/history/{identifier}").get(identifier)
            if save is None and not history:
                queue = self.json(client, "GET", "/queue")
                if not any(len(item) > 1 and item[1] == identifier
                           for key in ("queue_running", "queue_pending") for item in queue.get(key, [])):
                    # Между запросами задание могло перейти из очереди в историю.
                    history = self.json(client, "GET", f"/history/{identifier}").get(identifier)
                    if not history:
                        raise RuntimeError("Задание исчезло из истории и очереди ComfyUI")
            if history:
                frame = self.completed_frame(client, history, save=save, prefix=prefix)
                if frame is not None:
                    return frame
            cancel.wait(self.poll_s)

    def generate_job(self, prompt, reference, options, cancel, stopped, emit):
        if reference is not None:
            raise ValueError("basic-v1 принимает текст. Фото-референс не поддерживается")
        selected = ComfyOptions.model_validate(self.validate(options))
        prefix = "agentos_" + secrets.token_hex(12)
        preset = next((item for item in self.presets if item.name == selected.preset), None)
        graph = self.workflow(prompt_with_prefix(prompt, preset), selected, prefix)
        save = self.save_node(graph)
        client_id = secrets.token_hex(16)
        own = {"prompt_id": None, "last": None}

        def progress(event):
            # Только свой prompt и только смена шага: не больше одной записи на шаг.
            data = event.get("data") if event.get("type") == "progress" else None
            if not isinstance(data, dict) or data.get("prompt_id") not in (None, own["prompt_id"]):
                return
            value, total = data.get("value"), data.get("max")
            if isinstance(value, int) and isinstance(total, int) and 0 < total <= 1000 and value != own["last"]:
                own["last"] = value
                emit("comfy_progress", {"value": value, "max": total})

        with self.client() as client, self.progress_listener(client_id, progress):
            if cancel.is_set() or stopped.is_set():
                raise ImageCancelled()
            # Запрос не повторяется после неоднозначного HTTP-результата.
            result = self.json(client, "POST", "/prompt", json={"prompt": graph, "client_id": client_id})
            identifier = str(UUID(result["prompt_id"]))
            own["prompt_id"] = identifier
            emit("comfy_submission", {"prompt_id": identifier})
            return self.wait_for_frame(client, identifier, cancel, stopped, emit, save=save, prefix=prefix)
