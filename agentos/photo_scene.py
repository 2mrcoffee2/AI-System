"""Описание объекта по фото локальной VLM и передача в 3D-цикл."""

from __future__ import annotations

import base64
from pathlib import Path

from pydantic import BaseModel, Field

from .model_manager import ModelManager
from .scene_pipeline import (
    VISION_TOKEN_BUDGET,
    SceneRequirements,
    SceneResult,
    build_scene,
    vision_available,
)
from .tools.base import ToolError
from .tools.workspace import Workspace


class PhotoDescription(BaseModel):
    description: str = Field(min_length=1)
    features: list[str] = Field(default_factory=list)
    dimensions_mm: tuple[float, float, float] | None = None
    scale_evidence: str = ""
    confidence: float = Field(default=0, ge=0, le=1)


def describe_photo(path: str, workspace: str | Path, router,
                   model_manager: ModelManager | None = None) -> PhotoDescription:
    """Извлечь признаки; размеры разрешены только при видимом масштабе."""
    ws = Workspace(workspace)
    image = ws.resolve(path)
    if image.suffix.lower() not in {".png", ".jpg", ".jpeg"} or not image.is_file():
        raise ToolError("Нужно PNG или JPEG-фото в рабочей папке")
    if image.stat().st_size > 2_000_000:
        raise ToolError("Фото превышает лимит 2 МБ")
    if not vision_available(router):
        raise ToolError("Для фото нужна локальная модель: ollama pull qwen3-vl:4b")
    if model_manager:
        model_manager.switch("vision")
    with ws.open_file(path, "rb") as stream:
        data = stream.read(2_000_001)
    if len(data) > 2_000_000:
        raise ToolError("Фото превышает лимит 2 МБ")
    encoded = base64.b64encode(data).decode("ascii")
    prompt = ("Кратко опиши объект для 3D-моделирования: форма, детали, материал. "
              "Укажи размеры в миллиметрах только если на фото видна линейка или известный масштаб. "
              "Иначе dimensions_mm = null. Верни JSON по схеме. Не более пяти ключевых признаков.")
    return router.chat("vision", [{"role": "user", "content": prompt, "images": [encoded]}],
                       schema=PhotoDescription, think=False, num_predict=VISION_TOKEN_BUDGET).parsed


def build_scene_from_photo(path: str, router, data_dir: str | Path,
                           workspace: str | Path, *, backend: str = "openscad",
                           max_attempts: int = 3) -> SceneResult:
    manager = ModelManager(router)
    description = describe_photo(path, workspace, router, manager)
    requirements = SceneRequirements(
        description=description.description,
        features=description.features,
        dimensions_mm=description.dimensions_mm if description.scale_evidence.strip() else None,
    )
    result = build_scene(requirements, router, data_dir, workspace,
                         backend=backend, max_attempts=max_attempts)
    assumption = ("Размеры взяты из фото с видимым масштабом."
                  if description.scale_evidence.strip() and description.dimensions_mm
                  else "На фото нет подтверждённого масштаба; абсолютные размеры не проверялись.")
    report = Workspace(workspace).resolve("SCENE_REPORT.md")
    report.write_text(f"# 3D по фото\n\nОписание: {description.description}\n\n"
                      f"Уверенность: {description.confidence:.2f}\n\n"
                      f"Допущения: {assumption}\n\nСтатус: {result.status}\n",
                      encoding="utf-8", newline="\n")
    return result
