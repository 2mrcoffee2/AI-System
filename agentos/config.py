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
    seed: int | None = 42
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


class ResourcesCfg(BaseModel):
    min_free_memory_mb: int = Field(default=1024, ge=0)
    min_free_disk_mb: int = Field(default=512, ge=0)


class LoggingCfg(BaseModel):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    retention_days: int = Field(default=30, ge=1)
    max_log_mb: int = Field(default=10, ge=1)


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


class Config(BaseModel):
    version: int = 2
    ollama: OllamaCfg = Field(default_factory=OllamaCfg)
    roles: dict[str, RoleCfg]
    cloud: CloudCfg = Field(default_factory=CloudCfg)
    projects: ProjectsCfg = Field(default_factory=ProjectsCfg)
    resources: ResourcesCfg = Field(default_factory=ResourcesCfg)
    logging: LoggingCfg = Field(default_factory=LoggingCfg)
    sandbox: SandboxCfg = Field(default_factory=SandboxCfg)
    dependencies: DependenciesCfg = Field(default_factory=DependenciesCfg)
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


def migrate_config(data: dict) -> tuple[dict, bool]:
    """Поднять старую конфигурацию до версии 2 без изменения исходного файла."""
    if not isinstance(data, dict):
        raise ValueError("config.yaml должен содержать словарь настроек")
    version = data.get("version", 1)
    if not isinstance(version, int) or version < 1 or version > 2:
        raise ValueError(f"Версия конфигурации {version} не поддерживается")
    if version == 2:
        return data, False
    updated = dict(data)
    updated["version"] = 2
    if not isinstance(updated.get("projects", {}), dict):
        raise ValueError("Раздел projects должен быть словарём")
    updated.setdefault("projects", {})
    updated["projects"] = {"allowed_roots": [], **updated["projects"]}
    updated.setdefault("resources", {"min_free_memory_mb": 1024,
                                     "min_free_disk_mb": 512})
    return updated, True


def load_config(path: str | os.PathLike | None = None) -> Config:
    cfg_path = find_config(path)
    data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    data, _ = migrate_config(data)
    cfg = Config.model_validate(data)
    cfg.root = cfg_path.parent
    _load_dotenv(cfg.root / ".env")
    return cfg
