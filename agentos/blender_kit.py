"""Сборка CharacterSheet v2 в Blender без сети."""

import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, "/work")

from blender_asset import camera, check_export, mesh_metrics, render
from blender_cc0_body import build_cc0
from blender_cloth_checks import measure_cloth
from blender_forge import build_recipe
from blender_quadruped import build_quadruped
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


def facial_features(parts):
    body = parts.sheet["body"]
    skin = parts.material(body["skin"], "leather")
    dark = parts.material("#352A25", "cloth")
    bone = parts.material("#E3D5B6", "leather")
    brow, jaw = parts.marks["brow"], parts.marks["jaw"]

    def surface(x, z):
        hit, location, _, _ = parts.body.ray_cast(Vector((x*parts.h, -.4*parts.h, z)), Vector((0, 1, 0)))
        return location if hit else None

    if (nose := surface(0, (jaw.z+brow.z)/2)) is not None:
        parts.oval("Нос", nose, parts.size(.010, .013, .015), skin, "Head", rings=3, segments=8)
    expression = body.get("expression", "neutral")
    for side in (-1, 1):
        z = brow.z + parts.h*(.010 if expression != "stern" else .006)
        if (point := surface(.023 * side, z)) is not None:
            tilt = .005 if expression == "stern" else .001
            tip = point + Vector(parts.size(side*.018, .005, tilt))
            parts.beam("Бровь", point, tip, (.003*parts.h, .003*parts.h), dark, "Head", 6)
        ear = brow + Vector(parts.size(side*.049, .006, -.010))
        parts.oval("Ухо", ear, parts.size(.014, .009, .019), skin, "Head", rings=3, segments=8)
        if (cheek := surface(.026 * side, jaw.z + parts.h*.027)) is not None:
            parts.oval("Скула", cheek + Vector(parts.size(0, .004, 0)),
                       parts.size(.019, .008, .011), skin, "Head", rings=3, segments=8)
        if body.get("species") == "elf":
            anchor = brow + Vector(parts.size(side*.043, 0, -.006))
            tip = anchor + Vector(parts.size(side*.044, .011, .033))
            parts.beam("Эльфийское ухо", anchor, tip, (.013*parts.h, .001*parts.h), skin, "Head", 6)
        if body.get("species") == "orc" and (tusk := surface(.014 * side, jaw.z)) is not None:
            parts.beam("Клык", tusk, tusk + Vector(parts.size(0, -.009, .021)),
                       (.005*parts.h, .001*parts.h), bone, "Head", 6)
    mouth = []
    for index in range(-2, 3):
        curve = {"smile": .004, "neutral": 0, "stern": -.003}[expression]
        p = surface(index*.010, jaw.z + parts.h*(.006+curve*(index/2)**2))
        if p is not None:
            mouth.append(p + Vector(parts.size(0, -.002, 0)))
    if len(mouth) >= 2:
        parts.path("Рот", mouth, .0019*parts.h, dark, "Head")


def hands(parts, rig, body):
    """Сегменты кисти и опциональные цепочки костей пальцев."""
    skin = parts.material(body["skin"], "leather")
    articulated = body["style"] == "mid" and body.get("fingers")
    import_source = parts.sheet.get("cc0_preset")
    if import_source:
        return {"L": 5, "R": 5}
    segments = []
    held = {row["id"] for row in parts.sheet["accessories"]}
    right = bool({"sword", "staff"} & held)
    left = "bow" in held or (parts.sheet.get("bag") or {}).get("id") == "hand_bag"
    for side in ("L", "R"):
        palm, tip = (parts.marks[key + side] for key in ("palm", "fingers"))
        axis = (tip - palm).normalized()
        spread = Vector((0, 1, 0))
        for index, (name, length) in enumerate((("Index", .025), ("Middle", .032),
                                                ("Ring", .028), ("Little", .021))):
            if articulated:
                start = tip - axis * parts.h * .014 + spread * (index - 1.5) * parts.h * .013
                curl = -spread * parts.h * .011 if (right if side == "R" else left) else Vector((0, 0, 0))
                segments.append((side, name, start, axis * length * parts.h + curl))
        segments.append((side, "Thumb", palm - spread * parts.h * .013,
                         (axis * .009 - spread * .023) * parts.h))
    use_rig = articulated and body.get("finger_rig")
    phalanges = ("Proximal", "Intermediate", "Distal")
    if use_rig:
        bpy.context.view_layer.objects.active = rig
        rig.select_set(True)
        bpy.ops.object.mode_set(mode="EDIT")
        for side, name, start, vector in segments:
            parent = rig.data.edit_bones["Hand." + side]
            for i, phalanx in enumerate(phalanges):
                bone = rig.data.edit_bones.new(f"{name}.{phalanx}.{side}")
                bone.head = start + vector * i / 3
                bone.tail = start + vector * (i + 1) / 3
                bone.parent = parent
                parent = bone
        bpy.ops.object.mode_set(mode="OBJECT")
    for side, name, start, vector in segments:
        for i, phalanx in enumerate(phalanges if articulated else ("Thumb",)):
            count = 3 if articulated else 1
            root = start + vector * i / count
            tail = start + vector * (i + 1) / count
            radius = parts.h * (.007 if name == "Thumb" else .0057)
            bone = f"{name}.{phalanx}.{side}" if use_rig else "Hand." + side
            parts.beam("Палец " + name, root, tail, (radius, radius*.87), skin, bone, 5)
    return {side: 5 if articulated else 1 for side in ("L", "R")}


def demonstration(rig, names=None):
    """Два кадра сгиба для независимой проверки GLB."""
    names = names or [f"{name}.{side}" for side in ("L", "R") for name in ("LowerArm", "LowerLeg", "UpperArm")]
    names = [*names, *(bone.name for bone in rig.data.bones if ".Proximal." in bone.name)]
    for name in names:
        bone = rig.pose.bones[name]
        bone.rotation_mode = "XYZ"
        bone.rotation_euler.x = 0
        bone.keyframe_insert("rotation_euler", frame=1)
        bone.rotation_euler.x = math.pi / (8 if name.startswith("UpperArm") or ".Proximal." in name else 4)
        bone.keyframe_insert("rotation_euler", frame=16)


def build_character(sheet, generated=()):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.world = bpy.data.worlds.new("Студия")
    scene.unit_settings.system = "METRIC"
    scene.render.fps = 24
    scene.frame_start, scene.frame_end = 1, 16
    bends = None
    if sheet.get("creature"):
        body, rig, metrics, parts, rows, bends = build_quadruped(sheet)
    else:
        assemble_body = build_cc0 if sheet.get("cc0_preset") else build_body
        body, rig, marks, metrics = assemble_body(sheet["body"], sheet["pose"])
        parts = Parts(body, marks, sheet)
        body.data.materials.append(parts.material(sheet["body"]["skin"], "leather"))
        eyes(parts)
        facial_features(parts)
        finger_counts = hands(parts, rig, sheet["body"])
        metrics["bones"] = len(rig.data.bones)
        names = {obj.name.split(".")[0] for obj in parts.objects}
        metrics["anatomy"] = {"fingers": finger_counts,
                              "face": {key: key in names for key in ("Глаз", "Нос", "Бровь", "Рот", "Ухо")}}
        rows = []
        slots = ("hair", "headwear", "torso", "cloak", "belt", "bag", "legs", "footwear", "hands")
        chosen = [sheet[key] for key in slots if sheet[key] is not None] + sheet["accessories"] + sheet.get("anatomy", [])
        for part in chosen:
            start = len(parts.objects)
            rows.append(build_part(parts, part))
            if part.get("leaves"):
                leaves = [obj for obj in parts.objects[start:] if obj.name.split(".")[0] == "Лист"]
                rows.append(build_part(parts, {"id": "cloak_leaves", "material": "foliage", "color": part["leaf_color"],
                                               "seed": sheet["seed"], "count": part["leaf_count"],
                                               "size": part["leaf_size"]}, subset=leaves))
    if not sheet.get("creature"):
        for part in generated:
            obj, geometry = build_recipe(part["recipe"], part["radius"])
            for vertex in obj.data.vertices:
                vertex.co = marks[part["mark"]] + vertex.co * parts.h
            obj.data.materials.append(parts.material("#796E57", "leather"))
            parts.skin(obj, part["bone"])
            parts.objects.append(obj)
            rows.append({"id": part["id"], "feature": part["prompt"], "triangles": geometry["triangles"],
                         "budget_ok": geometry["valid"], "material": obj.data.materials[0].name,
                         "license": part["license"]})
    demonstration(rig, bends)
    scene.frame_set(1)
    cloth = measure_cloth(body, parts.shells, rig, scene) if not sheet.get("creature") else []
    bpy.ops.object.select_all(action="DESELECT")
    for obj in [body, *parts.objects]:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = body
    bpy.ops.object.join()
    body.name = sheet["name"]
    if len(body.data.materials) > MAX_MATERIALS:
        raise ValueError("Превышен бюджет материалов")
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
                             axis_forward="-Z", axis_up="Y", global_scale=1.0, apply_unit_scale=True,
                             bake_anim_use_all_actions=False, bake_anim_use_nla_strips=False)
    for filename, direction in (("preview.png", (1.15, -2.45, .58)), ("front.png", (0, -1, 0)),
                                ("side.png", (1, 0, 0)), ("back.png", (0, 1, 0)), ("left.png", (-1.15, -2.45, .58))):
        orient(direction)
        render(scene, filename)
    if sheet.get("creature"):
        orient((0, -1, .2))
    else:
        focus = (marks["brow"] + marks["jaw"]) / 2
        scene.camera.location = focus + Vector((0, -4, 0))
        scene.camera.rotation_euler = (focus - scene.camera.location).to_track_quat("-Z", "Y").to_euler()
        scene.camera.data.ortho_scale = parts.h * (.44 if sheet["body"]["chibi"] else .31)
    render(scene, "face.png")
    if not sheet.get("creature"):
        side = "L" if "bow" in parts.sockets else "R"
        focus = marks["palm" + side]
        scene.camera.location = focus + Vector((.4, -4, .55))
        scene.camera.rotation_euler = (focus - scene.camera.location).to_track_quat("-Z", "Y").to_euler()
        scene.camera.data.ortho_scale = parts.h*.24
    render(scene, "hands.png")
    materials = [mat.name for mat in body.data.materials]
    dimensions = list(body.dimensions)
    imported = check_export(True)
    checks = {
        **metrics["checks"], "part_budgets": all(row["budget_ok"] for row in rows),
        "roundtrip": imported["bones"] == metrics["bones"] and imported["triangles"] == triangles,
        "grip": all(socket.get("attached") for socket in parts.sockets.values()),
    }
    return {
        "body": metrics, "rig_quality": metrics["rig_quality"], "parts": rows,
        "grip_sockets": parts.sockets,
        "clothing": cloth,
        "triangles": triangles, "dimensions_m": dimensions, "meshes": 1, "materials": materials,
        "roundtrip": imported, "validity": {"status": "passed" if all(checks.values()) else "failed", "checks": checks},
    }


if __name__ == "__main__":
    data = json.loads(Path("/work/spec.json").read_text(encoding="utf-8"))
    result = build_character(data["spec"], data.get("generated_parts", ()))
    Path("/work/scene-report.json").write_text(json.dumps(data | result, ensure_ascii=False), encoding="utf-8")
