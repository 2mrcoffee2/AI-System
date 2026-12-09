"""Схемы запросов панели (pydantic). Выделено из panel.py (P5)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class NewTask(BaseModel):
    request: str = Field(min_length=1, max_length=20000)
    criteria: str = Field(default="", max_length=4000)
    mode: str = Field(default="confidential", pattern="^(confidential|open)$")
    role: str = Field(default="coder", pattern="^(fast|coder|heavy)$")
    verify: str = Field(default="auto", max_length=500)
    project_id: str | None = None
    # Допустимые значения проверяет реестр стеков в PanelWorker.add (понятный текст ошибки).
    stack: str = Field(default="python", min_length=1, max_length=40)
    # Только для стека unity: версия редактора, под которую пишутся скрипты (например 2022.3 или 2022.3.20f1).
    unity_version: str | None = Field(default=None, pattern=r"^\d{4}\.\d{1,2}(?:\.\d{1,3}[abfp]\d{1,3})?$")
    max_steps: int = Field(default=24, ge=1, le=100)
    timeout_s: int = Field(default=28800, ge=10, le=604800)
    autonomy: str = Field(default="autonomous-in-sandbox", pattern="^(ask-always|ask-risky|autonomous-in-sandbox)$")
    chat_id: str | None = None
    repository: str | None = Field(default=None, max_length=1000)


class NewProject(BaseModel):
    path: str = Field(min_length=3, max_length=1000)
    name: str = Field(min_length=1, max_length=100)
    mode: str = Field(default="mirror", pattern="^(mirror|direct)$")
    # Шаблон проверяет ProjectRegistry.add по реестру стеков.
    template: str = Field(default="empty", min_length=1, max_length=40)


class ProjectEdit(BaseModel):
    model_config = {"extra": "forbid"}
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=4000)
    stack: str = "python"
    preset: str = ""
    mode_sync: Literal["mirror", "direct"]
    privacy: Literal["confidential", "open"]
    confirm_open: bool = False
    confirm_sync: bool = False


class ProjectDeletion(BaseModel):
    name: str
    detach: bool = False


class ApprovalDecision(BaseModel):
    approval_id: str
    approved: bool


class SyncDecision(BaseModel):
    digest: str
    approved: bool
