"""Матрица одежды в Docker. В /work находится spec.json друида и модули Blender."""

import json
import sys
from pathlib import Path

import bpy

sys.path.insert(0, "/work")
from blender_cloth_checks import measure_cloth
from character_body import build_body
from character_parts import Parts, build_part

root = Path("/work")
rows = []
for style in ("mid", "low"):
    for profile in ("balanced", "slim", "heavy", "feminine", "child"):
        sheet = json.loads((root / "spec.json").read_text())["spec"]
        params = sheet["body"]
        params.update(build="slim" if profile == "child" else profile, style=style)
        if profile == "child":
            params.update(species="child", chibi=True, height_m=1.10)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        body, rig, marks, _ = build_body(params, "A")
        parts = Parts(body, marks, sheet)
        for slot in ("torso", "cloak", "legs"):
            if sheet[slot]:
                build_part(parts, sheet[slot])
        rows.append({"profile": profile, "style": style, "garments": measure_cloth(
            body, parts.shells, rig, bpy.context.scene)})
        (root / "matrix.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2))
