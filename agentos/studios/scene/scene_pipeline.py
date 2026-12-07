"""Цикл построения 3D-сцены с проверкой геометрии и локальной VLM."""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps
from pydantic import BaseModel, Field

from ...agent.engine import TaskService
from ...core import stacks
from ...core.bitmaps import MAX_PIXELS, MAX_UPLOAD
from ...core.model_manager import ModelManager
from ...core.router import AgentOSError
from ...core.sync_fs import SyncFiles
from ...tools.base import ToolError
from ...tools.sandbox import DockerExecutor
from ...tools.workspace import Workspace
from .scene_diagnostics import recorded_openscad_failure, scene_failure
from .scene_source import SCAD_NAME, source_files
from .scene_tools import InspectMeshArgs, RenderSceneArgs, SceneTools, openscad_command

# Бюджет включает внутреннее рассуждение thinking-варианта Qwen3-VL.
VISION_TOKEN_BUDGET = 3072
PHOTO_LAYOUT_TOKEN_BUDGET = 6144
PHOTO_REVIEW_TOKEN_BUDGET = 3500
UNASSESSABLE_PREVIEW = "Объект неразличим на превью"
OPENSCAD_STACK = stacks.Stack("openscad", "OpenSCAD", tests="none", review="none")
OPENSCAD_MESH = "_renders/model.stl"
OPENSCAD_DIGEST = "_renders/model.scad.sha256"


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


class PhotoVisualReview(VisualReview):
    arrangement_matches: bool
    proportions_match: bool
    explanation: str = Field(min_length=1)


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
    source: bytes | None = None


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


def _comparison_frame(render: bytes, reference: bytes) -> bytes:
    """Свести рендер и референс в один кадр без обрезки силуэтов."""
    canvas = Image.new("RGB", (656, 272), (235, 235, 235))
    for index, data in enumerate((render, reference)):
        with Image.open(BytesIO(data)) as source:
            frame = ImageOps.contain(source.convert("RGB"), (320, 272), method=Image.Resampling.LANCZOS)
        canvas.paste(frame, (index * 336 + (320 - frame.width) // 2, (272 - frame.height) // 2))
    output = BytesIO()
    canvas.save(output, "PNG")
    return output.getvalue()


def review_image(path: Path, requirements: SceneRequirements, router,
                 model_manager: ModelManager | None = None, *, on_sent=None, reference=None) -> VisualReview:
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
    schema = VisualReview
    budget = VISION_TOKEN_BUDGET
    if reference is None:
        prompt = ("Сначала определи, различим ли объект и позволяет ли ракурс, кадрирование и освещение "
                  "оценить его признаки. Если оценка невозможна, верни assessable=false, passed=false "
                  "и пустые списки признаков. Указывай отсутствие деталей только на читаемом кадре. "
                  "Описание: " + requirements.description
                  + "\nОбязательные признаки: " + ", ".join(requirements.features)
                  + ". При читаемом кадре укажи assessable=true. Верни JSON по схеме.")
    else:
        schema = PhotoVisualReview
        budget = PHOTO_REVIEW_TOKEN_BUDGET
        data = _comparison_frame(data, reference)
        prompt = ("One side-by-side image: render on the LEFT, reference on the RIGHT. Compare only the major shapes, "
                  "their front/back and left/right arrangement, and approximate relative heights and widths. "
                  "Ignore colors, lighting and background. If the render is unclear, set assessable=false. "
                  "Answer directly with the JSON verdict and one short Russian sentence.")
    if on_sent:
        on_sent(data)
    image = base64.b64encode(data).decode("ascii")
    result = router.chat("vision", [{"role": "user", "content": prompt, "images": [image]}],
                         schema=schema, think=False, num_predict=budget).parsed
    if not result.assessable:
        return unassessable_preview()
    if isinstance(result, PhotoVisualReview):
        result.passed = (result.passed and result.arrangement_matches and result.proportions_match
                         and bool(result.explanation.strip()))
    return result


def assess_preview(ws, relative, requirements, router, manager, visual_ready, on_stage, on_preview, attempt, reference=None):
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
    def sent(data):
        evidence = relative
        if reference is not None:
            evidence = f"_renders/vision-attempt-{attempt}.png"
            with ws.open_file(evidence, "wb") as stream:
                stream.write(data)
        on_preview(attempt, evidence, hashlib.sha256(data).hexdigest())

    return review_image(path, requirements, router, manager, on_sent=sent if on_preview else None,
                        reference=reference)


def build_scene(requirements: SceneRequirements, router, data_dir: str | Path,
                workspace: str | Path, *, backend: str = "openscad", max_attempts: int = 3,
                service_factory=TaskService, cancel_event=None, interrupt_event=None,
                on_stage=None, on_preview=None, on_check=None, reference=None) -> SceneResult:
    """Создать сценарий, визуализировать и вернуть замечания для следующей правки."""
    if backend not in {"openscad", "blender"}:
        raise ValueError("Цикл поддерживает OpenSCAD и Blender")
    ws = Workspace(workspace)
    cfg = router.cfg.sandbox
    def executor(work):
        return DockerExecutor(work, "agentos-sandbox:3d", cfg.memory, cfg.cpus, False)

    scene = SceneTools(ws, executor(ws))
    source_store = source_files(ws.root)
    script = SCAD_NAME if backend == "openscad" else "model.py"
    feedback = ""
    manager = ModelManager(router)
    visual_ready = vision_available(router)
    geometry, checks = None, {}
    failure = None
    for attempt in range(1, max_attempts + 1):
        if on_stage:
            on_stage("switch_model", attempt)
        manager.switch("coder")
        if on_stage:
            on_stage("model", attempt)
        instruction = (f"Создай 3D-сцену в {script} для {backend}. Описание: {requirements.description}. "
                       f"Признаки: {', '.join(requirements.features)}. "
                       "Размеры задавай в миллиметрах. "
                       + (f"Точные габариты XYZ: {requirements.dimensions_mm} мм. " if requirements.dimensions_mm else "")
                       + (f"Исправь замечания предыдущего рендера: {feedback}" if feedback else ""))
        service = service_factory(router, data_dir)
        options = {}
        verify = f"test -s {script}"
        if backend == "openscad":
            target = ws.resolve(OPENSCAD_MESH, writable=True)
            target.parent.mkdir(exist_ok=True)
            target.unlink(missing_ok=True)
            ws.resolve(OPENSCAD_DIGEST, writable=True).unlink(missing_ok=True)
            verify = (f"rm -f {OPENSCAD_MESH} {OPENSCAD_DIGEST} && sha256sum {script} > {OPENSCAD_DIGEST} && "
                      + openscad_command(script, OPENSCAD_MESH)
                      + f" && test -s {OPENSCAD_MESH} && sha256sum -c {OPENSCAD_DIGEST}")
            options.update(stack=OPENSCAD_STACK, criteria="OpenSCAD компилирует model.scad в непустой STL")
            if on_stage:
                options["on_verify"] = lambda entering, attempt=attempt: on_stage("openscad_verify" if entering else "model", attempt)
            instruction += (" Сохраняй раздельность предметов, учитывай отдельно высоту и ширину. "
                            "Камера смотрит со стороны отрицательных Y. X растёт вправо, Z вверх. "
                            "Сначала задай числовые координаты центров и проверь их: если A перед B, "
                            "то center_y(A) < center_y(B), например -10 < +10. "
                            "Для фото без заданных координат помести передний ряд на Y=0, дальний на положительном Y. "
                            "Если предметы стоят на опоре, их минимальный Z равен нулю. "
                            "Для центрированного тела на опоре его center_z = высота / 2. "
                            "sphere(r) всегда центрирована, параметра center у неё нет. Её высота и ширина равны 2*r. "
                            "До завершения подставь числа и проверь порядок высот всех тел из описания фото. "
                            "Если силуэты перекрываются на фото, сблизь тела по X и разнеси по Y, "
                            "чтобы в проекции они перекрывались, а в STL оставались раздельны. "
                            "При неизвестном масштабе соблюдай относительные пропорции. "
                            "Задай гладкость кривых поверхностей. Запиши только model.scad.")
        else:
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
        if on_check:
            on_check("script", attempt, {"status": "ok" if status == "done" else "fail", "child_id": task_id})
        if status != "done":
            failure = scene_failure("model", attempt, status, child_id=task_id, backend=backend,
                                    description=requirements.description)
            if backend == "openscad":
                failure = recorded_openscad_failure(Path(data_dir), failure)
            return SceneResult("agent_failed", attempt, ws.root, None, None, status, failure=failure)
        stage = "render"
        geometry, checks = None, {}
        source = None
        try:
            if on_stage:
                on_stage("render", attempt)
            if backend == "openscad":
                source = source_store.read(SCAD_NAME)
                if not source:
                    raise ToolError("Исходник OpenSCAD отсутствует")
                digest = SyncFiles(ws.root, 256, lambda _: False).read(OPENSCAD_DIGEST)
                verified = digest == f"{hashlib.sha256(source).hexdigest()}  {SCAD_NAME}\n".encode("ascii")
            else:
                verified = False
            mesh = (OPENSCAD_MESH if verified and ws.resolve(OPENSCAD_MESH).is_file()
                    else json.loads(scene.render(RenderSceneArgs(script=script, backend=backend, format="stl")))["path"])
            image = None
            try:
                image = json.loads(scene.render(RenderSceneArgs(script=script, backend=backend, format="png")))["path"]
            except ToolError:
                if backend != "blender":
                    raise
            if source is not None and source_store.read(SCAD_NAME) != source:
                raise ToolError("Исходник OpenSCAD изменился во время рендера")
            stage = "geometry"
            if on_stage:
                on_stage(stage, attempt)
            geometry = json.loads(scene.inspect(InspectMeshArgs(path=mesh)))
            checks = dict(geometry.get("checks") or {})
            problems = _geometry_feedback(geometry, requirements)
            if on_check:
                on_check("geometry", attempt, {"status": "fail" if problems else "ok", "detail": "; ".join(problems)})
            failure = scene_failure(stage, attempt, "review_failed", child_id=task_id) if problems else None
            stage = "vision" if visual_ready else "render"
            visual = assess_preview(ws, image, requirements, router, manager, visual_ready,
                                    on_stage, on_preview, attempt, reference) if visual_ready or backend == "blender" else None
            if backend == "blender" and visual is not None and not visual.assessable:
                stage = "reframe"
                if on_stage:
                    on_stage(stage, attempt)
                image = scene.preview_mesh(mesh)
                checks["preview"] = {"status": "ok", "detail": "Контрольный рендер экспортированного STL"}
                stage = "vision" if visual_ready else "reframe"
                visual = assess_preview(ws, image, requirements, router, manager, visual_ready,
                                        on_stage, on_preview, attempt, reference)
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
            if on_check:
                on_check("visual", attempt, checks["vision"])
        except InterruptedError:
            raise
        except (AgentOSError, ToolError, ValueError, OSError) as error:
            failure = scene_failure(stage, attempt, type(error).__name__, child_id=task_id)
            if stage == "vision" and reference is not None and isinstance(error, AgentOSError):
                checks["vision"] = {"status": "unavailable", "detail": failure["reason"]}
                if on_check:
                    on_check("visual", attempt, checks["vision"])
                return SceneResult("review_failed", attempt, ws.root, mesh, image,
                                   failure["reason"], geometry, checks, failure)
            problems = [str(error)]
            mesh = image = None
        if not problems:
            if visual_ready:
                return SceneResult("done", attempt, ws.root, mesh, image, "", geometry, checks, source=source)
            return SceneResult("geometry_only", attempt, ws.root, mesh, image,
                               "Визуальная проверка не выполнена: установите qwen3-vl:4b", geometry, checks,
                               source=source)
        feedback = "; ".join(problems)
    return SceneResult("review_failed", max_attempts, ws.root, mesh, image, feedback, geometry, checks, failure)


def unavailable_checks(checks: dict) -> list[str]:
    """Строки отчёта о проверках, которые не выполнялись, с причиной."""
    titles = {"watertight": "замкнутость", "normals": "нормали", "holes": "отверстия", "wall": "толщина стенок",
              "vision": "визуальная проверка"}
    return [f"{titles.get(name, name)}: {state.get('detail') or 'недоступно'}"
            for name, state in checks.items() if state.get("status") == "unavailable"]
