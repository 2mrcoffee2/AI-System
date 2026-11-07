"""Описание объекта по фото локальной VLM и передача в 3D-цикл."""

from __future__ import annotations

import base64
from pathlib import Path

from pydantic import BaseModel, Field

from .model_manager import ModelManager
from .scene_pipeline import SceneRequirements, SceneResult, build_scene
from .tools.base import ToolError
from .tools.workspace import Workspace


class PhotoDescription(BaseModel):
    description: str = Field(min_length=1)
    features: list[str] = Field(default_factory=list)
    dimensions_mm: tuple[float, float, float] | None = None
    scale_evidence: str = ""


def describe_photo(path: str, workspace: str | Path, router,
                   model_manager: ModelManager | None = None) -> PhotoDescription:
    """Извлечь признаки; размеры разрешены только при видимом масштабе."""
    image = Workspace(workspace).resolve(path)
    if image.suffix.lower() not in {".png", ".jpg", ".jpeg"} or not image.is_file():
        raise ToolError("Нужно PNG или JPEG-фото в рабочей папке")
    if image.stat().st_size > 2_000_000:
        raise ToolError("Фото превышает лимит 2 МБ")
    if "vision" not in router.cfg.roles:
        raise ToolError("Для фото настройте локальную роль vision")
    if model_manager:
        model_manager.switch("vision")
    encoded = base64.b64encode(image.read_bytes()).decode("ascii")
    prompt = ("Опиши объект для 3D-моделирования: форма, детали, материал. "
              "Укажи размеры в миллиметрах только если на фото видна линейка или известный масштаб. "
              "Иначе dimensions_mm = null. Верни JSON по схеме.")
    return router.chat("vision", [{"role": "user", "content": prompt, "images": [encoded]}],
                       schema=PhotoDescription, num_predict=500).parsed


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
    return build_scene(requirements, router, data_dir, workspace,
                       backend=backend, max_attempts=max_attempts)
