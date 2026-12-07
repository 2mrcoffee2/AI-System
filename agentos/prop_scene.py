"""Локальный подбор параметров и изолированная сборка игрового предмета."""

import json
import re
from pathlib import Path

import httpx

from .prop_sheet import PropParameters, PropSheet, prop_kind, rule_parameters
from .router import AgentOSError
from .scene_asset import (
    ASSET_FILES,
    observe_reference,
    report_with_quality,
    structured_scene,
)
from .scene_coverage import coverage, requested_features
from .scene_tools import ASSET_IMAGE, SceneTools
from .tools.base import ToolError
from .tools.sandbox import DockerExecutor
from .tools.workspace import Workspace

PROP_FILES = (
    *ASSET_FILES,
    "model.fbx",
    "back.png",
    "lod1.glb",
    "lod2.glb",
    "lod1.fbx",
    "lod2.fbx",
    "game.glb", "game.fbx", "detail-upper.png", "detail-lower.png",
)


def prepare_prop(
    prompt,
    features,
    router,
    stage,
    *,
    dimensions_mm=None,
    preset="godot",
    reference=None,
    style=None,
    seed=None,
):
    kind = prop_kind(prompt)
    if kind is None:
        raise ToolError("Укажите тип игрового предмета из каталога.")
    params = rule_parameters(kind, prompt, dimensions_mm)
    interpreter = "rules"
    observation = (
        observe_reference(reference, router, stage) if reference and router else None
    )
    if router is not None and "fast" in router.cfg.roles:
        context = prompt + "\n" + "\n".join(features)
        if observation:
            context += "\n" + observation.model_dump_json()
        messages = [
            {
                "role": "system",
                "content": f"Fill only geometry parameters for the predetermined type {kind}. "
                "Use metres. Retain the supplied defaults unless explicitly changed by the request.",
            },
            {
                "role": "user",
                "content": context + "\nDefaults: " + params.model_dump_json(),
            },
        ]
        try:
            proposed = structured_scene(
                router, "fast", messages, PropParameters, stage, "specify"
            )
            updates = proposed.model_dump(exclude_unset=True)
            # Явный размер и выбранные правилами стиль, вариант и seed сохраняются.
            if not dimensions_mm and not re.search(r"\d", prompt):
                selected = {k: v for k, v in updates.items()
                            if k in {"width_m", "depth_m", "height_m"} and .5 <= v / getattr(params, k) <= 2}
                if "count" in updates:
                    selected["count"] = updates["count"]
                params = params.model_copy(update=selected)
            interpreter = router.role("fast").model
        except (AgentOSError, OSError, httpx.HTTPError):
            pass
    overrides = {"kind": kind, "preset": preset}
    if style is not None:
        overrides["style"] = style
    if seed is not None:
        overrides["seed"] = seed
    spec = PropSheet(**(params.model_dump() | overrides))
    return {
        "provider": "blender-props",
        "vary_palette": seed is not None,
        "spec": spec.model_dump(),
        "prompt": prompt,
        "reference": observation.model_dump() if observation else None,
        "interpreter": interpreter,
        "requested_features": requested_features(prompt, features, router),
    }


def render_prop(work, sandbox, stage, data):
    ws = Workspace(work)
    source = Path(__file__).parent
    for name in ("blender_asset.py", "prop_geometry.py", "blender_kit_style.py", "blender_prop_import.py"):
        with ws.open_file(name, "w") as stream:
            stream.write((source / name).read_text(encoding="utf-8"))
    with ws.open_file("spec.json", "w") as stream:
        json.dump(data, stream, ensure_ascii=False)
    stage("render", 1)
    scene = SceneTools(
        ws, DockerExecutor(ws, ASSET_IMAGE, sandbox.memory, sandbox.cpus, False)
    )
    scene.render_asset((source / "blender_prop.py").read_text(encoding="utf-8"))
    stage("geometry", 1)
    with ws.open_file("scene-report.json") as stream:
        report = report_with_quality(json.load(stream))
    evidence = {feature: ("built", feature) for feature in report["parts"]}
    evidence[report["spec"]["style"] + "_poly"] = ("built", "style")
    if "canopy" in report["parts"]:
        evidence["leaves"] = ("approximated", "canopy")
    elif "cover" in report["parts"]:
        evidence["canopy"] = ("built", "cover")
    report["coverage"] = coverage(data["requested_features"], evidence)
    with ws.open_file("scene-report.json", "w") as stream:
        json.dump(report, stream, ensure_ascii=False)
    return ws, report
