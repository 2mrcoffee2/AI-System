"""Цикл построения 3D-сцены с проверкой геометрии и локальной VLM."""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path

from PIL import Image
from pydantic import BaseModel, Field

from . import stacks
from .bitmaps import MAX_PIXELS, MAX_UPLOAD
from .engine import TaskService
from .model_manager import ModelManager
from .router import AgentOSError
from .scene_diagnostics import scene_failure
from .scene_tools import InspectMeshArgs, RenderSceneArgs, SceneTools
from .tools.base import ToolError
from .tools.sandbox import DockerExecutor
from .tools.workspace import Workspace

# Бюджет включает внутреннее рассуждение thinking-варианта Qwen3-VL.
VISION_TOKEN_BUDGET = 3072
UNASSESSABLE_PREVIEW = "Объект неразличим на превью"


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
    assessable: bool = Field(default=True, description="Объект различим и ракурс позволяет оценить его признаки")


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
    failure: dict | None = None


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


def unassessable_preview() -> VisualReview:
    return VisualReview(passed=False, assessable=False, explanation=UNASSESSABLE_PREVIEW)


def preview_has_contrast(data: bytes) -> bool:
    """Отсеять почти однородный кадр по разбросу цвета, включая тёмные кадры."""
    try:
        with Image.open(BytesIO(data), formats=["PNG"]) as image:
            if image.width * image.height > MAX_PIXELS or getattr(image, "n_frames", 1) != 1:
                return False
            image.thumbnail((192, 192))
            frame = image.convert("RGBA")
    except (OSError, Image.DecompressionBombError):
        return False
    background = Image.new("RGBA", frame.size, (48, 48, 48, 255))
    histogram = Image.alpha_composite(background, frame).convert("RGB").histogram()
    cutoff = max(1, (frame.width * frame.height) // 200)
    for channel in range(3):
        bins = histogram[channel * 256:(channel + 1) * 256]
        low = next(i for i in range(256) if sum(bins[:i + 1]) >= cutoff)
        high = next(i for i in range(255, -1, -1) if sum(bins[i:]) >= cutoff)
        if high - low >= 10:
            return True
    return False


def review_image(path: Path, requirements: SceneRequirements, router,
                 model_manager: ModelManager | None = None, *, on_sent=None) -> VisualReview:
    """Передать читаемый рендер только локальной визуальной роли Ollama."""
    with path.open("rb") as stream:
        data = stream.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise ToolError("PNG превышает лимит 2 МБ для визуальной проверки")
    if not preview_has_contrast(data):
        return unassessable_preview()
    if not vision_available(router):
        raise ToolError("Визуальная модель не установлена: ollama pull qwen3-vl:4b")
    if model_manager:
        model_manager.switch("vision")
    image = base64.b64encode(data).decode("ascii")
    prompt = ("Сначала определи, различим ли объект и позволяет ли ракурс, кадрирование и освещение "
              "оценить его признаки. Если оценка невозможна, верни assessable=false, passed=false "
              "и пустые списки признаков. Указывай отсутствие деталей только на читаемом кадре. "
              "Описание: " + requirements.description
              + "\nОбязательные признаки: " + ", ".join(requirements.features)
              + ". При читаемом кадре укажи assessable=true. Верни JSON по схеме.")
    if on_sent:
        on_sent(hashlib.sha256(data).hexdigest())
    result = router.chat("vision", [{"role": "user", "content": prompt, "images": [image]}],
                         schema=VisualReview, think=False, num_predict=VISION_TOKEN_BUDGET)
    return result.parsed if result.parsed.assessable else unassessable_preview()


def assess_preview(ws, relative, requirements, router, manager, visual_ready, on_stage, on_preview, attempt):
    if relative is None:
        return unassessable_preview()
    path = ws.resolve(relative)
    if path.stat().st_size > MAX_UPLOAD:
        return unassessable_preview()
    if not visual_ready:
        with ws.open_file(relative, "rb") as stream:
            data = stream.read(MAX_UPLOAD + 1)
        return None if preview_has_contrast(data) else unassessable_preview()
    if on_stage:
        on_stage("vision", attempt)
    return review_image(path, requirements, router, manager, on_sent=(
        (lambda digest: on_preview(attempt, relative, digest)) if on_preview else None))


def build_scene(requirements: SceneRequirements, router, data_dir: str | Path,
                workspace: str | Path, *, backend: str = "openscad", max_attempts: int = 3,
                service_factory=TaskService, cancel_event=None, interrupt_event=None,
                on_stage=None, on_preview=None) -> SceneResult:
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
    failure = None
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
        options = {}
        verify = f"test -s {script}"
        if backend == "blender":
            instruction += (" Создай только model.py. Скрипт исполняется внутри Blender с bpy. "
                            "Удали стартовые объекты, настрой свет. Создай камеру и явно назначь её в bpy.context.scene.camera. "
                            "Поставь камеру вне сетки, направь на центр габаритов, помести всю модель в кадр. "
                            "Настраивай сцену API Blender 4.x: для сглаживания используй use_smooth у полигонов. "
                            "Оставь рендер и экспорт STL и PNG обёртке. После записи model.py вызови finish.")
            options["stack"] = stacks.get("3d")
            options["criteria"] = "model.py настраивает объекты и камеру сцены Blender через bpy"
            verify += (" && blender --background --threads 2 --python-exit-code 1 --python model.py"
                       """ --python-expr 'import bpy; assert bpy.context.scene.camera, "Назначьте камеру сцены"'""")
        task_id = service.run(instruction, workspace=ws.root, verify=verify,
                              executor_factory=executor, use_memory=False,
                              cancel_event=cancel_event, interrupt_event=interrupt_event, **options)
        status = service.store.task(task_id)["status"]
        if status != "done":
            return SceneResult("agent_failed", attempt, ws.root, None, None, status,
                               failure=scene_failure("model", attempt, status, child_id=task_id))
        stage = "render"
        geometry, checks = None, {}
        try:
            if on_stage:
                on_stage("render", attempt)
            mesh = json.loads(scene.render(RenderSceneArgs(script=script, backend=backend, format="stl")))["path"]
            image = None
            try:
                image = json.loads(scene.render(RenderSceneArgs(script=script, backend=backend, format="png")))["path"]
            except ToolError:
                if backend != "blender":
                    raise
            stage = "geometry"
            if on_stage:
                on_stage(stage, attempt)
            geometry = json.loads(scene.inspect(InspectMeshArgs(path=mesh)))
            checks = dict(geometry.get("checks") or {})
            problems = _geometry_feedback(geometry, requirements)
            failure = scene_failure(stage, attempt, "review_failed", child_id=task_id) if problems else None
            stage = "vision" if visual_ready else "render"
            visual = assess_preview(ws, image, requirements, router, manager, visual_ready,
                                    on_stage, on_preview, attempt) if visual_ready or backend == "blender" else None
            if backend == "blender" and visual is not None and not visual.assessable:
                stage = "reframe"
                if on_stage:
                    on_stage(stage, attempt)
                image = scene.preview_mesh(mesh)
                checks["preview"] = {"status": "ok", "detail": "Контрольный рендер экспортированного STL"}
                stage = "vision" if visual_ready else "reframe"
                visual = assess_preview(ws, image, requirements, router, manager, visual_ready,
                                        on_stage, on_preview, attempt)
            if visual is not None and not visual.assessable:
                checks["vision"] = {"status": "unavailable", "detail": UNASSESSABLE_PREVIEW}
                failure = scene_failure(stage, attempt, "preview_unassessable", child_id=task_id)
                problems.append(UNASSESSABLE_PREVIEW + ". Исправь кадрирование и освещение.")
            elif visual is not None:
                checks["vision"] = {"status": "ok" if visual.passed and not visual.missing_features else "fail",
                                    "detail": visual.explanation}
                if not visual.passed or visual.missing_features:
                    failure = failure or scene_failure(stage, attempt, "review_failed", child_id=task_id)
                    problems.append(visual.explanation or "Не все визуальные признаки подтверждены")
                    problems.extend("Нет признака: " + item for item in visual.missing_features)
            else:
                checks["vision"] = {"status": "unavailable", "detail": "визуальная модель не установлена: "
                                    "ollama pull qwen3-vl:4b"}
        except InterruptedError:
            raise
        except (AgentOSError, ToolError, ValueError, OSError) as error:
            failure = scene_failure(stage, attempt, type(error).__name__, child_id=task_id)
            problems = [str(error)]
            mesh = image = None
        if not problems:
            if visual_ready:
                return SceneResult("done", attempt, ws.root, mesh, image, "", geometry, checks)
            return SceneResult("geometry_only", attempt, ws.root, mesh, image,
                               "Визуальная проверка не выполнена: установите qwen3-vl:4b", geometry, checks)
        feedback = "; ".join(problems)
    return SceneResult("review_failed", max_attempts, ws.root, mesh, image, feedback, geometry, checks, failure)


def unavailable_checks(checks: dict) -> list[str]:
    """Строки отчёта о проверках, которые не выполнялись, с причиной."""
    titles = {"watertight": "замкнутость", "normals": "нормали", "holes": "отверстия", "wall": "толщина стенок",
              "vision": "визуальная проверка"}
    return [f"{titles.get(name, name)}: {state.get('detail') or 'недоступно'}"
            for name, state in checks.items() if state.get("status") == "unavailable"]
