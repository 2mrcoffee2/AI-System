"""Проверяемое описание игрового объекта и сборка в контейнере Blender."""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .router import StructuredOutputError
from .scene_tools import ASSET_IMAGE, SceneTools
from .tools.base import ToolError
from .tools.sandbox import DockerExecutor
from .tools.workspace import Workspace

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Color = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
ModelKind = Literal["humanoid", "robot", "quadruped", "lantern", "crate", "barrel", "tree", "unsupported"]
CHARACTERS = {"humanoid", "robot", "quadruped"}
ASSET_FILES = ("model.glb", "model.blend", "preview.png", "front.png", "scene-report.json")
ASSET_SCRIPT = Path(__file__).with_name("blender_asset.py").read_text(encoding="utf-8")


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
    head_size: float = Field(ge=0.75, le=1.35, description="1 is standard, 1.32 oversized, .8 small.")
    limb_length: float = Field(ge=0.8, le=1.2, description="1 is standard, .8 short, 1.2 long.")
    style: Literal["rounded", "low_poly", "blocky"]
    pose: Literal["neutral", "stride", "ready"]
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
        except StructuredOutputError:
            if attempt == 2:
                raise


def build_asset_spec(prompt, features, reference, mode, router, stage, on_observation=None):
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
    role = "fast" if "fast" in router.cfg.roles else "coder"
    constraint = ("Select humanoid, robot, quadruped, or unsupported. Set rigged true only for humanoids "
                  "whose prompt asks for rigging or animation." if mode == "character" else
                  "Select lantern, crate, barrel, or tree when that is the named object. "
                  "Use unsupported for requests outside these families. Never substitute a different object.")
    request = prompt
    if features:
        request += "\nRequired features: " + "; ".join(features)
    if observation:
        request += "\nObserved reference: " + observation.model_dump_json()
    messages = [
        {"role": "system", "content": (
            "Return one JSON object with every field in the schema. Translate the requested design literally. "
            "Primary is body or jacket, secondary is limb/pants or secondary surface, accent is trim. "
            "Face is skin or muzzle, use #B88165 for unstated human skin. Copy explicitly requested hex colors. "
            "If the request asks to preserve reference colors, use the three hex colors in the observation. "
            "Use the requested height, proportions, style and pose. For an omitted ratio, use 1. "
            "Mark mask, boots, backpack and horns true when requested or visible. Count antennae. "
            "Use tufted for a long tail with a tuft. Unsupported lists only details without a schema field, "
            "otherwise []. Inferred is [] for text-only or lists unseen surfaces for image references. " + constraint)},
        {"role": "user", "content": request},
    ]
    spec = structured_scene(router, role, messages, AssetSpec, stage, "specify")
    if spec.kind == "unsupported":
        raise ToolError("Выбранный игровой режим не поддерживает этот тип объекта. Для произвольной сцены выберите Blender.")
    if (spec.kind in CHARACTERS) != (mode == "character") or (spec.rigged and spec.kind != "humanoid"):
        raise ToolError("Описание выходит за пределы выбранного типа Blender. Уточните форму объекта и тип скелета.")
    return spec, observation, router.role(role).model


def render_asset(work, sandbox, stage, data):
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
    return ws, report
