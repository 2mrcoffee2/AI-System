"""Загрузка и валидация config.yaml."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field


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
    max_sync_file_mb: int = Field(default=50, ge=1)
    # Слова, которые НИКОГДА не должны уйти в облако (названия проектов, кодовые имена, клиенты).
    sensitive_terms: list[str] = Field(default_factory=list)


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


class DependenciesCfg(BaseModel):
    python: list[str] = Field(default_factory=lambda: ["fastapi", "flask", "httpx", "pydantic",
                                                      "requests", "typer", "pytest"])
    npm: list[str] = Field(default_factory=lambda: ["typescript", "express", "zod", "vitest"])

class ComfyUICfg(BaseModel):
    enabled: bool = False
    endpoint: str = "http://127.0.0.1:8188"
    timeout_s: int = Field(default=300, ge=10, le=1800)
    workflow: Literal["basic-v1"] = "basic-v1"


class TelegramCfg(BaseModel):
    enabled: bool = False
    allowed_users: list[int] = Field(default_factory=list)
    allowed_chats: list[int] = Field(default_factory=list)
    project_id: str | None = None
    role: str = "fast"
    checkpoint: str = ""
    image_workflow: Literal["basic-v1", "pony-v6-xl"] = "basic-v1"


class Config(BaseModel):
    ollama: OllamaCfg = Field(default_factory=OllamaCfg)
    roles: dict[str, RoleCfg]
    cloud: CloudCfg = Field(default_factory=CloudCfg)
    projects: ProjectsCfg = Field(default_factory=ProjectsCfg)
    sandbox: SandboxCfg = Field(default_factory=SandboxCfg)
    dependencies: DependenciesCfg = Field(default_factory=DependenciesCfg)
    comfyui: ComfyUICfg = Field(default_factory=ComfyUICfg)
    unity: UnityCfg = Field(default_factory=UnityCfg)
    telegram: TelegramCfg = Field(default_factory=TelegramCfg)
    workspace_root: str = "workspace"
    audit_log: str = "logs/cloud_audit.jsonl"
    # Корень проекта (папка с config.yaml). Не читается из файла.
    root: Path = Path(".")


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
    candidates.append(Path(__file__).resolve().parent.parent / "config.yaml")
    for c in candidates:
        if c.is_file():
            return c
    raise FileNotFoundError(
        "config.yaml не найден. Запускайте из папки проекта или задайте AGENTOS_CONFIG."
    )


def load_config(path: str | os.PathLike | None = None) -> Config:
    cfg_path = find_config(path)
    data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    cfg = Config.model_validate(data)
    cfg.root = cfg_path.parent
    _load_dotenv(cfg.root / ".env")
    return cfg
