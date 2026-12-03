"""Сборка CharacterSheet v2 в Blender без сети."""

import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, "/work")

from blender_asset import camera, check_export, mesh_metrics, render
from character_body import build_body
from character_parts import MAX_MATERIALS, Parts, build_part


def eyes(parts):
    """Условные глаза, размещённые на поверхности лица."""
    mat = parts.material("#352A25", "cloth")
    brow = parts.marks["brow"]
    for side in (-1, 1):
        x = side * parts.h * (.028 if parts.sheet["body"]["chibi"] else .023)
        z = brow.z - parts.h * .001
        origin = Vector((x, -.29 * parts.h, z))
        hit, location, _normal, _index = parts.body.ray_cast(origin, Vector((0, 1, 0)))
        if hit:
            parts.oval("Глаз", location + Vector((0, -.001*parts.h, 0)),
                       parts.size(.009, .004, .0053), mat, "Head", rings=3, segments=8)


def demonstration(rig):
    """Два кадра сгиба для независимой проверки GLB."""
    for side in ("L", "R"):
        for name in ("LowerArm", "LowerLeg"):
            bone = rig.pose.bones[f"{name}.{side}"]
            bone.rotation_mode = "XYZ"
            bone.rotation_euler.x = 0
            bone.keyframe_insert("rotation_euler", frame=1)
            bone.rotation_euler.x = math.pi / 4
            bone.keyframe_insert("rotation_euler", frame=16)


def build_character(sheet):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.world = bpy.data.worlds.new("Студия")
    scene.unit_settings.system = "METRIC"
    scene.render.fps = 24
    scene.frame_start, scene.frame_end = 1, 16
    body, rig, marks, metrics = build_body(sheet["body"], sheet["pose"])
    parts = Parts(body, marks, sheet)
    body.data.materials.append(parts.material(sheet["body"]["skin"], "leather"))
    eyes(parts)
    rows = []
    slots = ("hair", "headwear", "torso", "cloak", "belt", "bag", "legs", "footwear", "hands")
    chosen = [sheet[key] for key in slots if sheet[key] is not None] + sheet["accessories"]
    for part in chosen:
        start = len(parts.objects)
        rows.append(build_part(parts, part))
        if part.get("leaves"):
            leaves = [obj for obj in parts.objects[start:] if obj.name.split(".")[0] == "Лист"]
            rows.append(build_part(parts, {"id": "cloak_leaves", "material": "foliage", "color": part["leaf_color"],
                                           "seed": sheet["seed"], "count": part["leaf_count"],
                                           "size": part["leaf_size"]}, subset=leaves))
    bpy.ops.object.select_all(action="DESELECT")
    for obj in [body, *parts.objects]:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = body
    bpy.ops.object.join()
    body.name = sheet["name"]
    if len(body.data.materials) > MAX_MATERIALS:
        raise ValueError("Превышен бюджет материалов")
    demonstration(rig)
    scene.frame_set(1)
    bpy.context.view_layer.update()
    triangles = mesh_metrics(body)
    orient = camera(scene, body)
    if sheet["white_background"]:
        scene.world.color = (1, 1, 1)
    orient((1.15, -2.45, .58))
    rig.select_set(True)
    bpy.ops.wm.save_as_mainfile(filepath="/work/model.blend", compress=True)
    bpy.ops.export_scene.gltf(filepath="/work/model.glb", export_format="GLB",
                              use_selection=True, export_animations=True)
    bpy.ops.export_scene.fbx(filepath="/work/model.fbx", use_selection=True, add_leaf_bones=False,
                             bake_anim_use_all_actions=False, bake_anim_use_nla_strips=False)
    for filename, direction in (("preview.png", (1.15, -2.45, .58)), ("front.png", (0, -1, 0)),
                                ("side.png", (1, 0, 0)), ("back.png", (0, 1, 0))):
        orient(direction)
        render(scene, filename)
    materials = [mat.name for mat in body.data.materials]
    dimensions = list(body.dimensions)
    imported = check_export(True)
    checks = {
        **metrics["checks"], "part_budgets": all(row["budget_ok"] for row in rows),
        "roundtrip": imported["bones"] == metrics["bones"] and imported["triangles"] == triangles,
    }
    return {
        "body": metrics, "rig_quality": metrics["rig_quality"], "parts": rows,
        "triangles": triangles, "dimensions_m": dimensions, "meshes": 1, "materials": materials,
        "roundtrip": imported, "validity": {"status": "passed" if all(checks.values()) else "failed", "checks": checks},
    }


if __name__ == "__main__":
    data = json.loads(Path("/work/spec.json").read_text(encoding="utf-8"))
    result = build_character(data["spec"])
    Path("/work/scene-report.json").write_text(json.dumps(data | result, ensure_ascii=False), encoding="utf-8")
