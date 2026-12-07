"""Загрузка и валидация config.yaml."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, Field, StrictInt, ValidationError, model_validator

from ..resources import REPO_ROOT
from ..studios.scene.neural_config import Neural3DCfg


class OllamaCfg(BaseModel):
    base_url: str = "http://localhost:11434"
    keep_alive: str = "10m"


class RoleCfg(BaseModel):
    model: str
    num_ctx: int = 8192
    temperature: float = 0.2
    think: bool | None = None
    timeout_s: float = 600
    description: str = ""
    # T19.2: сколько держать модель роли в памяти после запроса ("10m", "0", "-1").
    # None — общее ollama.keep_alive.
    keep_alive: str | None = None


class ContextCfg(BaseModel):
    """T19.3: экономия контекста модели. Выключение флагов возвращает прежнее поведение (замер «до»)."""
    read_cache: bool = True       # повторное чтение неизменного файла — короткая отсылка
    smart_truncate: bool = True   # усечение «начало + конец + строки ошибок из середины»
    edit_hint: bool = True        # подсказка править существующие файлы через edit_file


class SchedulingCfg(BaseModel):
    """T19.2: очередь панели группирует задачи по модели, чтобы реже перезагружать GPU."""
    group_by_model: bool = True
    # Защита от голодания: задача, ждущая дольше, берётся по порядку очереди.
    max_wait_s: int = Field(default=600, ge=0)
    # Прогрев следующей роли, только если она помещается в свободную видеопамять с запасом.
    # По умолчанию выключен (тесты и чужие конфиги не трогают Ollama); включается в config.yaml.
    prewarm: bool = False
    prewarm_margin_mib: int = Field(default=512, ge=0)


class CloudProviderCfg(BaseModel):
    name: str
    base_url: str
    model: str
    api_key_env: str


class CloudCfg(BaseModel):
    enabled: bool = False
    base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    model: str = "gemini-3.5-flash"
    api_key_env: str = "GEMINI_API_KEY"
    timeout_s: float = 120
    providers: list[CloudProviderCfg] = Field(default_factory=list)


class ProjectsCfg(BaseModel):
    default_mode: Literal["confidential", "open"] = "confidential"
    allowed_roots: list[str] = Field(default_factory=list)
    coding_roots: list[str] = Field(default_factory=lambda: ["~/projects"])
    max_sync_file_mb: int = Field(default=50, ge=1)
    # Слова, которые НИКОГДА не должны уйти в облако (названия проектов, кодовые имена, клиенты).
    sensitive_terms: list[str] = Field(default_factory=list)


class ResearchDepth(BaseModel):
    """Пресет глубины исследования: лимиты источников и времени. Значения по умолчанию
    заданы в `default_research_depths()` и переопределяются в config.yaml (см. docs/RESEARCH.md)."""
    label: str
    max_queries: int = Field(ge=1)     # сколько поисковых фраз после декомпозиции
    max_sources: int = Field(ge=1)     # сколько источников отобрать
    max_pages: int = Field(ge=1)       # сколько страниц прочитать
    page_timeout_s: float = Field(ge=1.0)
    page_max_chars: int = Field(ge=1)  # максимум знаков сохраняемой выдержки


class ResearchCfg(BaseModel):
    """Настройки вкладки «Исследования». Провайдер поиска подключается отдельно."""
    analyze_role: str = "heavy"        # роль/модель анализа по умолчанию
    decompose_role: str = "small"      # роль для декомпозиции запроса
    depths: dict[str, ResearchDepth] = Field(default_factory=dict)
    search_enabled: bool = True        # глобальный переключатель интернет-поиска
    fetch_enabled: bool = True         # глобальный переключатель получения страниц


def default_research_depths() -> dict[str, ResearchDepth]:
    """Пресеты по умолчанию; числа задокументированы в config.yaml и docs/RESEARCH.md."""
    return {
        "fast": ResearchDepth(label="Быстрый", max_queries=3, max_sources=8, max_pages=3,
                              page_timeout_s=10, page_max_chars=20_000),
        "standard": ResearchDepth(label="Стандартный", max_queries=6, max_sources=15, max_pages=8,
                                  page_timeout_s=15, page_max_chars=60_000),
        "deep": ResearchDepth(label="Глубокий", max_queries=12, max_sources=40, max_pages=20,
                              page_timeout_s=20, page_max_chars=120_000),
    }


class UnityCfg(BaseModel):
    """Ссылочные сборки Unity человека. Задаются только в config.local.yaml, не моделью и не API."""
    # Например C:\Program Files\Unity\Hub\Editor\<версия>\Editor\Data\Managed\UnityEngine
    managed_path: str | None = None
    # Явное разрешение монтировать каталог в песочницу (только чтение).
    allow_mount: bool = False
    # Где может лежать каталог; путь вне этих корней отклоняется.
    allowed_roots: list[str] = Field(default_factory=list)
    version: str = "2022.3"


class SandboxCfg(BaseModel):
    mode: Literal["docker", "local"] = "docker"   # local: БЕЗ изоляции, только если вы сами так решили
    image: str = "agentos-sandbox:py"
    memory: str = "2g"
    cpus: float = 2.0
    default_timeout_s: int = 120
    max_timeout_s: int = 1800
    allow_network: bool = False
    max_output_chars: int = 8000
    # T19.4: команды одной задачи идут в одном контейнере (docker exec) с теми же флагами.
    # Между командами процессы завершаются и /tmp очищается; false — новый контейнер на команду.
    warm: bool = True


class DependenciesCfg(BaseModel):
    python: list[str] = Field(default_factory=lambda: ["fastapi", "flask", "httpx", "pydantic",
                                                      "requests", "typer", "pytest"])
    npm: list[str] = Field(default_factory=lambda: ["typescript", "express", "zod", "vitest"])

class ComfyPreset(BaseModel):
    """Пресет генерации для checkpoint; данные только меняют параметры, узлов графа не добавляют."""
    name: str = Field(min_length=1, max_length=60)
    match: str = Field(default="", max_length=120)  # подстрока имени checkpoint (буквы и цифры); "" — любой
    workflow: Literal["basic-v1", "sdxl-pony-v1"] = "basic-v1"
    sizes: list[tuple[int, int]] = Field(default_factory=lambda: [(1024, 1024)])
    steps: int = Field(default=25, ge=1, le=80)
    sampler: str = "euler_ancestral"
    cfg: float = Field(default=7.0, ge=1.0, le=30.0)
    prefix: str = Field(default="", max_length=400)      # префикс качества к запросу
    negative: str = Field(default="", max_length=2000)   # негативный запрос по умолчанию
    style: str = Field(default="", max_length=400)       # необязательная стилевая добавка (T19.10)
    title: str = Field(default="", max_length=80)        # подпись в панели
    # Подбирать автоматически по имени checkpoint. Стилевые пресеты библиотеки — только по выбору человека.
    auto: bool = True


PONY_PREFIX = "score_9, score_8_up, score_7_up"
PONY_NEGATIVE = ("score_4, score_5, score_6, low quality, blurry, bad anatomy, extra fingers, text, watermark, "
                 "child, loli, shota, underage, young")
SDXL_NEGATIVE = "low quality, blurry, bad anatomy, extra fingers, text, watermark, jpeg artifacts"


def default_presets() -> list[ComfyPreset]:
    """Библиотека пресетов (T19.10). Пресет меняет только параметры и текст запроса, узлов графа не добавляет."""
    pony = {"match": "ponydiffusionv6", "workflow": "sdxl-pony-v1", "sampler": "euler_ancestral", "cfg": 7.0,
            "prefix": PONY_PREFIX, "negative": PONY_NEGATIVE}
    return [
        ComfyPreset(name="pony-v6-xl", title="Pony V6 XL: базовый", sizes=[(832, 1216), (1024, 1024)], steps=25, **pony),
        ComfyPreset(name="pony-portrait", title="Pony: портрет", sizes=[(832, 1216)], steps=25, auto=False,
                    style="portrait, upper body, detailed face, soft lighting", **pony),
        ComfyPreset(name="pony-landscape", title="Pony: пейзаж", sizes=[(1216, 832)], steps=25, auto=False,
                    style="wide shot, scenery, detailed background", **pony),
        ComfyPreset(name="pony-draft", title="Pony: черновик (быстро)", sizes=[(832, 1216)], steps=12, auto=False, **pony),
        ComfyPreset(name="sdxl-basic", title="SDXL: базовый", match="", workflow="basic-v1", sizes=[(1024, 1024)],
                    steps=25, sampler="euler_ancestral", cfg=7.0, negative=SDXL_NEGATIVE, auto=False),
        ComfyPreset(name="sdxl-draft", title="SDXL: черновик (быстро)", match="", workflow="basic-v1",
                    sizes=[(1024, 1024)], steps=12, sampler="euler_ancestral", cfg=6.0, negative=SDXL_NEGATIVE,
                    auto=False),
    ]


class ComfyUICfg(BaseModel):
    enabled: bool = False
    endpoint: str = "http://127.0.0.1:8188"
    # Кадр Pony 832×1216 на GTX 1660 Ti с --lowvram идёт около 180 с: лимит с запасом.
    timeout_s: int = Field(default=900, ge=10, le=3600)
    workflow: Literal["basic-v1", "sdxl-pony-v1"] = "basic-v1"
    presets: list[ComfyPreset] = Field(default_factory=default_presets)
    # Лимит готового PNG (референсы по-прежнему до 2 МБ).
    max_result_mb: int = Field(default=16, ge=1, le=64)


class ImagesCfg(BaseModel):
    prompt_writer_role: str = "fast"


class VideoCfg(BaseModel):
    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"
    worker_python: str = ""
    worker_kind: Literal["native", "windows"] = "native"
    hf_home: str = ""
    staging_root: str = ""
    prompt_writer_role: str = "fast"


class TelegramCfg(BaseModel):
    enabled: bool = False
    auto_reply_owner: bool = False
    polling: bool = False
    owner_id: StrictInt | None = Field(default=None, gt=0)
    allowed_ids: list[StrictInt] = Field(default_factory=list)

    @model_validator(mode="after")
    def include_owner(self):
        if self.owner_id is not None and self.owner_id not in self.allowed_ids:
            self.allowed_ids.append(self.owner_id)
        return self

    allowed_users: list[int] = Field(default_factory=list)
    allowed_chats: list[int] = Field(default_factory=list)
    project_id: str | None = None
    role: str = "fast"
    checkpoint: str = ""
    image_workflow: Literal["basic-v1", "sdxl-pony-v1", "pony-v6-xl"] = "basic-v1"


class StatusCfg(BaseModel):
    timeout_s: float = Field(default=8, gt=0, le=60)
    ttl_s: float = Field(default=60, gt=0, le=600)


PrintLength = Annotated[float, Field(gt=0, le=5000)]


class PrintProfile(BaseModel):
    volume_mm: tuple[PrintLength, PrintLength, PrintLength] = (220, 220, 250)
    nozzle_mm: float = Field(default=.4, gt=0, le=10)
    layer_mm: float = Field(default=.2, gt=0, le=10)
    min_wall_mm: float = Field(default=.8, gt=0, le=100)


class PrintCfg(BaseModel):
    profile: PrintProfile | None = None
    volume_mm: tuple[PrintLength, PrintLength, PrintLength] = (200, 200, 200)
    min_wall_mm: float = Field(default=1.2, gt=0, le=100)
    min_detail_mm: float = Field(default=.8, gt=0, le=100)
    overhang_angle_deg: float = Field(default=45, gt=0, lt=90)

    def analysis_settings(self):
        values = self.model_dump(exclude={"profile"})
        if not self.profile:
            return values
        profile = self.profile.model_dump()
        for setting in ("volume_mm", "min_wall_mm"):
            if setting in self.model_fields_set:
                profile[setting] = values[setting]
        return values | profile


class Config(BaseModel):
    default_body: Literal["own", "makehuman"] = "own"
    cc0_body_dir: Path | None = None
    status: StatusCfg = Field(default_factory=StatusCfg)
    ollama: OllamaCfg = Field(default_factory=OllamaCfg)
    roles: dict[str, RoleCfg]
    cloud: CloudCfg = Field(default_factory=CloudCfg)
    projects: ProjectsCfg = Field(default_factory=ProjectsCfg)
    sandbox: SandboxCfg = Field(default_factory=SandboxCfg)
    print: PrintCfg = Field(default_factory=PrintCfg)
    neural_3d: Neural3DCfg = Field(default_factory=Neural3DCfg)
    dependencies: DependenciesCfg = Field(default_factory=DependenciesCfg)
    comfyui: ComfyUICfg = Field(default_factory=ComfyUICfg)
    images: ImagesCfg = Field(default_factory=ImagesCfg)
    video: VideoCfg = Field(default_factory=VideoCfg)
    unity: UnityCfg = Field(default_factory=UnityCfg)
    scheduling: SchedulingCfg = Field(default_factory=SchedulingCfg)
    context: ContextCfg = Field(default_factory=ContextCfg)
    telegram: TelegramCfg = Field(default_factory=TelegramCfg)
    research: ResearchCfg = Field(default_factory=ResearchCfg)
    workspace_root: str = "workspace"
    audit_log: str = "logs/cloud_audit.jsonl"
    # Корень проекта (папка с config.yaml). Не читается из файла.
    root: Path = Path(".")

    @model_validator(mode="after")
    def _fill_research_depths(self):
        if not self.research.depths:
            self.research.depths = default_research_depths()
        return self


def _load_dotenv(path: Path) -> None:
    """Минимальный разбор .env без внешних зависимостей. Уже заданные переменные не трогаем."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip("'\"")
        if key and value and key not in os.environ:
            os.environ[key] = value


def find_config(explicit: str | os.PathLike | None = None) -> Path:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    if os.environ.get("AGENTOS_CONFIG"):
        candidates.append(Path(os.environ["AGENTOS_CONFIG"]))
    candidates.append(Path.cwd() / "config.yaml")
    candidates.append(REPO_ROOT / "config.yaml")
    for c in candidates:
        if c.is_file():
            return c
    raise FileNotFoundError(
        "config.yaml не найден. Запускайте из папки проекта или задайте AGENTOS_CONFIG."
    )


def _read_config(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError):
        raise ValueError(f"Не удалось прочитать конфигурацию {path}. Проверьте YAML и доступ к файлу.") from None
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"Конфигурация {path} должна содержать YAML-словарь.")  # noqa: TRY004 — неверный формат файла
    return data


def _merge_config(base: dict, local: dict) -> dict:
    merged = base.copy()
    for key, value in local.items():
        previous = merged.get(key)
        merged[key] = _merge_config(previous, value) if isinstance(previous, dict) and isinstance(value, dict) else value
    return merged


def load_config(path: str | os.PathLike | None = None) -> Config:
    cfg_path = find_config(path)
    data = _read_config(cfg_path)
    local_path = cfg_path.with_name("config.local.yaml")
    source = str(cfg_path)
    local = {}
    if path is None and not os.environ.get("AGENTOS_CONFIG") and local_path.is_file():
        local = _read_config(local_path)
        data = _merge_config(data, local)
        source += f" и {local_path}"
    try:
        cfg = Config.model_validate(data)
    except ValidationError:
        raise ValueError(f"Некорректная конфигурация {source}. Проверьте типы и допустимые значения параметров.") from None
    cfg.root = cfg_path.parent
    cfg.neural_3d.read_local_enablement(local)
    _load_dotenv(cfg.root / ".env")
    return cfg
