"""Проверяемое описание игрового объекта и сборка в контейнере Blender."""

from __future__ import annotations

import base64
import json
import re
from io import BytesIO
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from .fidelity import fidelity as measure_fidelity
from .router import AgentOSError, StructuredOutputError
from .scene_coverage import coverage, legacy_evidence, requested_features
from .scene_tools import ASSET_IMAGE, SceneTools
from .tools.base import ToolError
from .tools.sandbox import DockerExecutor
from .tools.workspace import Workspace

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Color = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
ModelKind = Literal["humanoid", "robot", "quadruped", "lantern", "crate", "barrel", "tree", "unsupported"]
CHARACTERS = {"humanoid", "robot", "quadruped"}
ASSET_FILES = ("model.glb", "model.blend", "preview.png", "front.png", "side.png", "scene-report.json")
ASSET_SCRIPT = Path(__file__).with_name("blender_asset.py").read_text(encoding="utf-8")

# F3.1/F3.2: критерии качества персонажа. Валидность (замкнутость, импорт GLB, число
# треугольников) измеряет пригодность файла, а не качество модели, поэтому качество —
# отдельное поле отчёта с отдельной шкалой 1–5 и отдельным статусом.
CRITERIA = (
    ("recognizable", "узнаваемость"),
    ("silhouette", "силуэт"),
    ("face", "лицо"),
    ("hands", "руки"),
    ("outfit", "одежда"),
    ("color", "цвет"),
    ("mesh", "рабочая сетка"),
)
CRITERION_KEYS = tuple(key for key, _ in CRITERIA)
QUALITY_UNRATED = ("Качество не оценено. «Модель собрана и валидна» не значит «модель хорошая»: "
                   "оценку даёт набор evals/3d (scripts/eval_3d.py).")


def quality_state(scores: dict | None = None, *, source: str = "") -> dict:
    """Поле «качество» рядом с «валидность»: без оценок — статус not_assessed.

    scores — оценки 1–5 по ключам CRITERION_KEYS; неполный набор тоже не оценка.
    """
    usable = {key: scores[key] for key in CRITERION_KEYS
              if isinstance((scores or {}).get(key), (int, float)) and not isinstance(scores[key], bool)}
    if len(usable) != len(CRITERION_KEYS):
        return {"status": "not_assessed", "detail": QUALITY_UNRATED, "scores": None,
                "average": None, "source": source or None}
    average = round(sum(usable.values()) / len(usable), 2)
    return {"status": "assessed", "scores": usable, "average": average, "source": source or None,
            "detail": "Средняя оценка качества " + f"{average} из 5 по {len(usable)} критериям"}


class AssetSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Label
    kind: ModelKind
    primary: Color
    secondary: Color
    accent: Color
    face: Color
    height_m: float = Field(ge=0.08, le=12, description="Use the specified height in meters.")
    build: Literal["slim", "balanced", "stocky"]
    head_size: float = Field(ge=0.6, le=1.45, description="1 is standard, 1.32 oversized, .8 small.")
    limb_length: float = Field(ge=0.8, le=1.2, description="1 is standard, .8 short, 1.2 long.")
    style: Literal["rounded", "low_poly", "blocky"]
    pose: Literal["neutral", "stride", "ready", "a_pose", "t_pose"]
    outfit: Literal["plain", "jacket", "armor", "overalls"]
    mask: bool
    boots: bool
    backpack: bool
    antennae: int = Field(ge=0, le=4)
    ears: Literal["round", "pointed", "long"]
    tail: Literal["none", "short", "long", "tufted"]
    horns: bool
    rigged: bool
    inferred: list[Label] = Field(max_length=8)
    unsupported: list[Label] = Field(max_length=8)
    species: Literal["human", "fox", "other"] = "other"
    white_background: bool = False
    visor: bool = False
    shoulder: Literal["none", "left", "right"] = "none"
    satchel: bool = False
    boot_color: Color | None = None

    @field_validator("pose", mode="before")
    @classmethod
    def pose_spelling(cls, value):
        if isinstance(value, str):
            return value.strip().casefold().replace("-", "_").replace(" ", "_")
        return value

    @field_validator("head_size", "limb_length", mode="before")
    @classmethod
    def supported_ratio(cls, value, info):
        if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value < 4:
            low, high = (0.6, 1.45) if info.field_name == "head_size" else (0.8, 1.2)
            return min(high, max(low, value))
        return value


class ReferenceObservation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    silhouette: Label
    proportions: Label
    primary: Color = Field(description="Approximate hex color of the largest visible body region.")
    secondary: Color = Field(description="Approximate hex color of limbs, garments, or the next largest region.")
    accent: Color = Field(description="Approximate hex color of small visible accents. Repeat a color if absent.")
    materials: list[Label] = Field(min_length=1, max_length=5)
    clothing: list[Label] = Field(max_length=6)
    accessories: list[Label] = Field(max_length=6)
    inferred: list[Label] = Field(max_length=8)


_PRINT = re.compile(r"\b(?:print(?:able|ed)?|mounting plate|bracket|through.holes?)\b|кронштейн|креп[её]ж|отверсти|печат",
                    re.IGNORECASE)
_CHARACTER = re.compile(
    r"\b(?:characters?|humanoid|human|explorer|robot|android|creature|quadruped|animal|fox|wolf|ranger)\b"
    r"|персонаж|человек|робот|андроид|звер|существ|лис[ауы]|волк|четвероног", re.IGNORECASE)
_GAME_PROP = re.compile(r"\b(?:lantern|crate|barrel|tree)\b|фонар[ьи]|ящик|бочк|дерево", re.IGNORECASE)
# G.3: ключевые слова, по которым kind предметов определяется детерминированно, а не
# ответом модели — иначе «oak tree» в режиме prop может прилетать как humanoid/quadruped.
_PROP_KIND = (
    ("tree", re.compile(r"\btrees?\b|\boaks?\b|дерев(?!янн)|дуб", re.IGNORECASE)),
    ("lantern", re.compile(r"\blanterns?\b|фонар[ьи]", re.IGNORECASE)),
    ("crate", re.compile(r"\bcrates?\b|ящик", re.IGNORECASE)),
    ("barrel", re.compile(r"\bbarrels?\b|бочк", re.IGNORECASE)),
)


def scene_route(backend, mode, prompt, dimensions, hole_count):
    if mode:
        return "blender", mode, False
    if backend == "auto" and (dimensions or hole_count is not None or _PRINT.search(prompt)):
        return "openscad", None, True
    if backend != "openscad" and _CHARACTER.search(prompt):
        return "blender", "character", backend == "auto"
    if backend == "auto":
        return "blender", "prop" if _GAME_PROP.search(prompt) else None, True
    return backend, None, False


def structured_scene(router, role, messages, schema, stage, phase, *, vision=False):
    """Вторая попытка проверяет тот же ввод с большим бюджетом вывода."""
    for attempt, budget in enumerate((1152, 3072) if not vision else (2200, 5500), start=1):
        stage(phase, attempt)
        try:
            return router.chat(role, messages, schema=schema, think=vision and attempt == 2,
                               num_predict=budget, max_retries=0, keep_alive=0).parsed
        except StructuredOutputError as error:
            if attempt == 2:
                raise
            messages = [*messages, {"role": "user", "content":
                        "Repair the JSON against the supplied schema. Validation: " + error.detail}]


def explicit_design(prompt):
    """Сохранить однозначные указания об анатомии, позе и экипировке."""
    text = prompt.casefold()
    design = {}
    if re.search(r"\bfox\b|лис[ауы]", text):
        design["species"] = "fox"
        if re.search(r"two legs|biped|двух лап", text):
            design.update(kind="humanoid", ears="pointed", tail="tufted")
        elif re.search(r"four legs|four-legged|quadruped|четыр[её]х лап", text):
            design["kind"] = "quadruped"
    for letter, pose in (("a", "a_pose"), ("t", "t_pose")):
        if re.search(rf"\b{letter}[-_ ]pose\b", text):
            design["pose"] = pose
    if "white background" in text:
        design["white_background"] = True
    if design.get("species") == "fox" and not re.search(r"#[0-9a-f]{6}|\b(?:white fox|black fox|blue fox)\b", text):
        design.update(primary="#D97028", secondary="#CE6226", accent="#2D2427", face="#F2DFBA")
    if "low poly" in text or "low-poly" in text:
        design["style"] = "low_poly"
    if "raised visor" in text:
        design["visor"] = True
    if "shoulder plate" in text:
        design["shoulder"] = "right" if "right shoulder" in text else "left"
    if "satchel" in text:
        design["satchel"] = True
    if "layered" in text and "armor" in text:
        design["outfit"] = "armor"
    if match := re.search(r"boots?\s+(#[0-9a-f]{6})|(#[0-9a-f]{6})\s+boots?", text):
        design.update(boot_color=match[1] or match[2], boots=True)
    if "kind" not in design:
        for kind, pattern in _PROP_KIND:
            if pattern.search(text):
                design["kind"] = kind
                break
    return design


def observe_reference(reference, router, stage, on_observation=None):
    observation = None
    if reference:
        encoded = base64.b64encode(reference).decode("ascii")
        observation = structured_scene(
            router, "vision", [{"role": "user", "images": [encoded], "content":
                "Return the JSON fields directly. Describe the largest visible subject in short phrases. "
                "Give silhouette, body proportions, visible materials, clothing and accessories with their counts. "
                "Use approximate #RRGGBB for visible main color, secondary color, and accent. "
                "Put guesses about the hidden rear only in inferred. Use [] for absent clothing or accessories."}],
            ReferenceObservation, stage, "describe_photo", vision=True)
        if on_observation:
            on_observation(observation)
    return observation


def build_asset_spec(prompt, features, reference, mode, router, stage, on_observation=None):
    observation = observe_reference(reference, router, stage, on_observation)
    design = explicit_design(prompt)
    complex_asset = bool({"visor", "shoulder", "satchel"} & design.keys())
    role = "coder" if complex_asset and "coder" in router.cfg.roles else "fast" if "fast" in router.cfg.roles else "coder"
    constraint = ("Select humanoid, robot, quadruped, or unsupported. Set rigged true only for humanoids "
                  "whose prompt asks for rigging or animation." if mode == "character" else
                  "Select lantern, crate, barrel, or tree when that is the named object. "
                  "Use unsupported for requests outside these families. Never substitute a different object.")
    request = prompt
    if features:
        request += "\nRequired features: " + "; ".join(features)
    if observation:
        request += "\nObserved reference: " + observation.model_dump_json()
    if design:
        request += "\nExplicit requirements already extracted: " + json.dumps(design, ensure_ascii=False)
    messages = [
        {"role": "system", "content": (
            "Return one JSON object with every field in the schema. Translate the requested design literally. "
            "Primary is body or jacket, secondary is limb/pants or secondary surface, accent is trim. "
            "Face is skin or muzzle, use #B88165 for unstated human skin. Copy explicitly requested hex colors. "
            "If the request asks to preserve reference colors, use the three hex colors in the observation. "
            "Species and anatomy are separate. A fox on two legs is humanoid. "
            "Use a_pose or t_pose as requested. For an omitted ratio, use 1. "
            "Mark mask, boots, backpack and horns true when requested or visible. Count antennae. "
            "Use tufted for a long tail with a tuft. Unsupported lists only details without a schema field, "
            "otherwise []. Inferred is [] for text-only or lists unseen surfaces for image references. " + constraint)},
        {"role": "user", "content": request},
    ]
    try:
        spec = structured_scene(router, role, messages, AssetSpec, stage, "specify")
    except (AgentOSError, OSError):
        if role != "coder" or "fast" not in router.cfg.roles:
            raise
        role = "fast"
        spec = structured_scene(router, role, messages, AssetSpec, stage, "specify")
    spec = AssetSpec.model_validate(spec.model_dump() | design)
    if spec.kind == "unsupported":
        raise ToolError("Выбранный игровой режим не поддерживает этот тип объекта. Для произвольной сцены выберите Blender.")
    if (spec.kind in CHARACTERS) != (mode == "character") or (spec.rigged and spec.kind != "humanoid"):
        expected = "персонажа (humanoid/robot/quadruped)" if mode == "character" else "предмет (lantern/crate/barrel/tree)"
        raise ToolError(
            f"Описание выходит за пределы выбранного типа Blender: модель выбрала «{spec.kind}», "
            f"а для режима «{mode}» ожидается {expected}. Уточните форму объекта и тип скелета."
        )
    return spec, observation, router.role(role).model


def report_with_quality(report: dict, scores: dict | None = None) -> dict:
    """F3.2: 3D-отчёт несёт измерения валидности и отдельное поле качества.

    Сборка, замкнутость и повторный импорт GLB — это валидность файла. Качество
    (похожа ли модель на запрошенное) измеряется отдельно набором evals/3d.
    """
    return {**report, "quality": quality_state(scores)}


def render_asset(work, sandbox, stage, data, reference_image: bytes | None = None):
    """reference_image — исходное фото (не описание): H.5 сравнивает с ним front.png.

    fidelity — подсказка для выбора кандидата, не замена оценки владельца (см. quality_state).
    """
    ws = Workspace(work)
    with ws.open_file("spec.json", "w") as stream:
        json.dump(data, stream, ensure_ascii=False)
    stage("render", 1)
    scene = SceneTools(ws, DockerExecutor(ws, ASSET_IMAGE, sandbox.memory, sandbox.cpus, False))
    scene.render_asset(ASSET_SCRIPT)
    stage("geometry", 1)
    with ws.open_file("scene-report.json", "r") as stream:
        report = json.load(stream)
    if not report.get("roundtrip") or not report.get("triangles"):
        raise ToolError("Blender не подтвердил повторный импорт GLB.")
    requested = data.get("requested_features")
    if requested is None:
        requested = requested_features(data.get("prompt", ""), data.get("features", ()))
    report["coverage"] = coverage(requested, legacy_evidence(data["spec"]))
    front = ws.resolve("front.png")
    if reference_image and front.is_file():
        report["fidelity"] = measure_fidelity(front, BytesIO(reference_image))
    with ws.open_file("scene-report.json", "w") as stream:
        json.dump(report, stream, ensure_ascii=False)
    return ws, report
