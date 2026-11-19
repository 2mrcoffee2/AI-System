"""Цикл построения 3D-сцены с проверкой геометрии и локальной VLM."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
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
    # T19.11: требования к отверстиям и стенкам (None — не проверять).
    hole_count: int | None = Field(default=None, ge=0, le=200)
    hole_diameter_mm: float | None = Field(default=None, gt=0, le=100_000)
    hole_tolerance_mm: float | None = Field(default=None, ge=0, le=1000)
    hole_diameters_mm: list[float] = Field(default_factory=list, max_length=50)
    min_wall_mm: float | None = Field(default=None, gt=0, le=1000)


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
    # T19.11: отчёт геометрии из контейнера и статус каждой проверки (ok, fail, unavailable).
    geometry: dict | None = None
    checks: dict = field(default_factory=dict)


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
    return problems + _detail_feedback(data, requirements)


def _check_state(data: dict, name: str) -> dict:
    return (data.get("checks") or {}).get(name) or {"status": "unavailable", "detail": "проверка не выполнялась"}


def _detail_feedback(data: dict, requirements: SceneRequirements) -> list[str]:
    """T19.11: нормали, отверстия и стенки. Требование к недоступной проверке — тоже замечание."""
    problems = []
    normals = _check_state(data, "normals")
    if normals["status"] == "fail":
        problems.append("Нормали: " + normals["detail"])
    problems += hole_feedback(data, requirements)
    if requirements.min_wall_mm is not None:
        wall = data.get("wall")
        if _check_state(data, "wall")["status"] != "ok" or not wall:
            problems.append("Толщина стенок не проверена: " + _check_state(data, "wall")["detail"])
        elif wall["min_mm"] < requirements.min_wall_mm:
            problems.append(f"Стенка тоньше нужного: {wall['min_mm']} мм при минимуме {requirements.min_wall_mm} мм")
    return problems


def hole_feedback(data: dict, requirements: SceneRequirements) -> list[str]:
    problems = []
    holes = data.get("holes") or []
    wanted_holes = (requirements.hole_count is not None or requirements.hole_diameters_mm
                    or requirements.hole_diameter_mm is not None)
    if wanted_holes and _check_state(data, "holes")["status"] != "ok":
        problems.append("Отверстия не проверены: " + _check_state(data, "holes")["detail"])
    elif wanted_holes:
        if requirements.hole_count is not None and len(holes) != requirements.hole_count:
            problems.append(f"Отверстий {len(holes)}, нужно {requirements.hole_count}: "
                            + (", ".join(f"Ø{hole['diameter_mm']} ({hole['kind']})" for hole in holes) or "нет"))
        free = [hole["diameter_mm"] for hole in holes]
        target = requirements.hole_diameters_mm
        if requirements.hole_diameter_mm is not None:
            target = [requirements.hole_diameter_mm] * (requirements.hole_count or len(holes) or 1)
        for expected in target:
            limit = requirements.hole_tolerance_mm
            if limit is None:
                limit = max(0.2, expected * 0.05)
            match = min(free, key=lambda value, expected=expected: abs(value - expected), default=None)
            if match is None or abs(match - expected) > limit:
                problems.append(f"Нет отверстия Ø{expected} мм (допуск ±{round(limit, 2)}): найдены "
                                + (", ".join(f"Ø{value}" for value in free) or "нет"))
            else:
                free.remove(match)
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
    geometry, checks = None, {}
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
            checks = dict(geometry.get("checks") or {})
            problems = _geometry_feedback(geometry, requirements)
            if visual_ready:
                if on_stage:
                    on_stage("vision", attempt)
                visual = review_image(ws.resolve(image), requirements, router, manager)
                checks["vision"] = {"status": "ok" if visual.passed and not visual.missing_features else "fail",
                                    "detail": visual.explanation}
                if not visual.passed or visual.missing_features:
                    problems.append(visual.explanation or "Не все визуальные признаки подтверждены")
                    problems.extend("Нет признака: " + item for item in visual.missing_features)
            else:
                checks["vision"] = {"status": "unavailable", "detail": "визуальная модель не установлена: "
                                    "ollama pull qwen3-vl:4b"}
        except (ToolError, ValueError, OSError) as error:
            problems = [str(error)]
            mesh = image = None
        if not problems:
            if visual_ready:
                return SceneResult("done", attempt, ws.root, mesh, image, "", geometry, checks)
            return SceneResult("geometry_only", attempt, ws.root, mesh, image,
                               "Визуальная проверка не выполнена: установите qwen3-vl:4b", geometry, checks)
        feedback = "; ".join(problems)
    return SceneResult("review_failed", max_attempts, ws.root, mesh, image, feedback, geometry, checks)


def unavailable_checks(checks: dict) -> list[str]:
    """Строки отчёта о проверках, которые не выполнялись, с причиной."""
    titles = {"watertight": "замкнутость", "normals": "нормали", "holes": "отверстия", "wall": "толщина стенок",
              "vision": "визуальная проверка"}
    return [f"{titles.get(name, name)}: {state.get('detail') or 'недоступно'}"
            for name, state in checks.items() if state.get("status") == "unavailable"]
