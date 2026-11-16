"""Цикл построения 3D-сцены с проверкой геометрии и локальной VLM."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, Field

from .engine import TaskService
from .model_manager import ModelManager
from .scene_tools import InspectMeshArgs, RenderSceneArgs, SceneTools
from .tools.base import ToolError
from .tools.sandbox import DockerExecutor
from .tools.workspace import Workspace


class SceneRequirements(BaseModel):
    description: str = Field(min_length=1)
    features: list[str] = Field(default_factory=list)
    dimensions_mm: tuple[float, float, float] | None = None
    tolerance: float = Field(default=0.15, ge=0, le=1)
    watertight: bool = True


class VisualReview(BaseModel):
    passed: bool
    visible_features: list[str] = Field(default_factory=list)
    missing_features: list[str] = Field(default_factory=list)
    explanation: str = ""


@dataclass(frozen=True)
class SceneResult:
    status: str
    attempts: int
    workspace: Path
    mesh: str | None
    image: str | None
    feedback: str


def vision_available(router) -> bool:
    """Проверить, установлена ли локальная визуальная модель."""
    if "vision" not in router.cfg.roles:
        return False
    if not hasattr(router, "installed_models"):
        return True
    model = router.role("vision").model
    return model in router.installed_models()


def _geometry_feedback(data: dict, requirements: SceneRequirements) -> list[str]:
    problems = []
    if requirements.watertight and not data.get("watertight"):
        problems.append("Сетка не замкнута")
    if requirements.dimensions_mm is not None:
        measured = data.get("extents", [])
        if len(measured) != 3:
            problems.append("Нет измерений габаритов")
        else:
            for axis, actual, expected in zip("XYZ", measured, requirements.dimensions_mm):
                if expected <= 0 or abs(actual - expected) > expected * requirements.tolerance:
                    problems.append(f"Размер {axis}: получено {actual}, нужно {expected} мм")
    return problems


def review_image(path: Path, requirements: SceneRequirements, router,
                 model_manager: ModelManager | None = None) -> VisualReview:
    """Передать рендер только локальной визуальной роли Ollama."""
    if not vision_available(router):
        raise ToolError("Визуальная модель не установлена: ollama pull qwen3-vl:4b")
    if path.stat().st_size > 2_000_000:
        raise ToolError("PNG превышает лимит 2 МБ для визуальной проверки")
    if model_manager:
        model_manager.switch("vision")
    image = base64.b64encode(path.read_bytes()).decode("ascii")
    prompt = ("Проверь изображение 3D-объекта. Описание: " + requirements.description
              + "\nОбязательные признаки: " + ", ".join(requirements.features)
              + ". Верни JSON по схеме, явно перечисли отсутствующие признаки.")
    result = router.chat("vision", [{"role": "user", "content": prompt, "images": [image]}],
                         schema=VisualReview, num_predict=350)
    return result.parsed


def build_scene(requirements: SceneRequirements, router, data_dir: str | Path,
                workspace: str | Path, *, backend: str = "openscad", max_attempts: int = 3,
                service_factory=TaskService, cancel_event=None, interrupt_event=None,
                on_stage=None) -> SceneResult:
    """Создать сценарий, визуализировать и вернуть замечания для следующей правки."""
    if backend not in {"openscad", "blender"}:
        raise ValueError("Цикл поддерживает OpenSCAD и Blender")
    ws = Workspace(workspace)
    cfg = router.cfg.sandbox
    def executor(work):
        return DockerExecutor(work, "agentos-sandbox:3d", cfg.memory, cfg.cpus, False)

    scene = SceneTools(ws, executor(ws))
    script = "model.scad" if backend == "openscad" else "model.py"
    feedback = ""
    manager = ModelManager(router)
    visual_ready = vision_available(router)
    for attempt in range(1, max_attempts + 1):
        if on_stage:
            on_stage("model", attempt)
        manager.switch("coder")
        instruction = (f"Создай 3D-сцену в {script} для {backend}. Описание: {requirements.description}. "
                       f"Признаки: {', '.join(requirements.features)}. "
                       "Размеры задавай в миллиметрах. "
                       + (f"Точные габариты XYZ: {requirements.dimensions_mm} мм. " if requirements.dimensions_mm else "")
                       + (f"Исправь замечания предыдущего рендера: {feedback}" if feedback else ""))
        service = service_factory(router, data_dir)
        task_id = service.run(instruction, workspace=ws.root, verify=f"test -s {script}",
                              executor_factory=executor, use_memory=False,
                              cancel_event=cancel_event, interrupt_event=interrupt_event)
        if service.store.task(task_id)["status"] != "done":
            return SceneResult("agent_failed", attempt, ws.root, None, None,
                               service.store.task(task_id)["status"])
        try:
            if on_stage:
                on_stage("render", attempt)
            mesh = json.loads(scene.render(RenderSceneArgs(script=script, backend=backend, format="stl")))["path"]
            image = json.loads(scene.render(RenderSceneArgs(script=script, backend=backend, format="png")))["path"]
            geometry = json.loads(scene.inspect(InspectMeshArgs(path=mesh)))
            problems = _geometry_feedback(geometry, requirements)
            if visual_ready:
                if on_stage:
                    on_stage("vision", attempt)
                visual = review_image(ws.resolve(image), requirements, router, manager)
                if not visual.passed or visual.missing_features:
                    problems.append(visual.explanation or "Не все визуальные признаки подтверждены")
                    problems.extend("Нет признака: " + item for item in visual.missing_features)
        except (ToolError, ValueError, OSError) as error:
            problems = [str(error)]
            mesh = image = None
        if not problems:
            if visual_ready:
                return SceneResult("done", attempt, ws.root, mesh, image, "")
            return SceneResult("geometry_only", attempt, ws.root, mesh, image,
                               "Визуальная проверка не выполнена: установите qwen3-vl:4b")
        feedback = "; ".join(problems)
    return SceneResult("review_failed", max_attempts, ws.root, mesh, image, feedback)
