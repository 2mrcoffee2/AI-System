"""Описание объекта по фото локальной VLM и передача в 3D-цикл."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from .model_manager import ModelManager
from .router import StructuredOutputError
from .scene_pipeline import (
    PHOTO_LAYOUT_TOKEN_BUDGET,
    VISION_TOKEN_BUDGET,
    SceneRequirements,
    SceneResult,
    build_scene,
    vision_available,
)
from .tools.base import ToolError
from .tools.workspace import Workspace

PhotoText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class PhotoDescription(BaseModel):
    description: PhotoText
    features: list[str] = Field(default_factory=list)
    dimensions_mm: tuple[float, float, float] | None = None
    scale_evidence: str = ""
    confidence: float = Field(default=0, ge=0, le=1)


class PhotoLayout(PhotoDescription):
    position: PhotoText = Field(description="Положение предметов слева направо и в глубину")
    proportions: PhotoText = Field(description="Сравнение высот и ширин предметов")
    support: PhotoText = Field(description="Видимая поверхность опоры или указание, что опора неясна")


def describe_photo(path: str, workspace: str | Path, router,
                   model_manager: ModelManager | None = None, *, layout: bool = False) -> PhotoDescription:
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
    schema = PhotoDescription
    budget = VISION_TOKEN_BUDGET
    if layout:
        prompt = ("Briefly identify the shapes and compare their heights and widths. Infer front and back from "
                  "visible contour overlap. State left/right and front/back in position, relative heights and widths "
                  "in proportions, and the ground surface in support. Use short Russian strings. "
                  "Skip physical dimensions unless there is a visible scale. Return JSON.")
        schema = PhotoLayout
        budget = PHOTO_LAYOUT_TOKEN_BUDGET
    messages = [{"role": "user", "content": prompt, "images": [encoded]}]
    try:
        photo = router.chat("vision", messages, schema=schema, think=False,
                            num_predict=budget, max_retries=0).parsed
    except StructuredOutputError as error:
        if not error.empty_thinking:
            raise
        # Ollama может вернуть только thinking, даже если запрос явно его отключил.
        photo = router.chat("vision", messages, schema=schema, think=True,
                            num_predict=budget, max_retries=0).parsed
    if isinstance(photo, PhotoLayout):
        photo.description += (
            f"\nРасположение: {photo.position}\nОтносительные размеры: {photo.proportions}\nОпора: {photo.support}"
        )
    return photo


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
