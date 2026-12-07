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
from blender_character_clips import bake_clips
from blender_cloth_checks import measure_cloth
from blender_forge import build_recipe
from blender_kit_style import export_slots, mark_slot, palette
from blender_quadruped import build_quadruped
from blender_unity_checks import check_unity
from character_body import build_body
from character_parts import Parts, build_part


def eyes(parts):
    """Условные глаза, размещённые на поверхности лица."""
    mat = parts.material(parts.sheet["body"].get("eyes", "#352A25"), "cloth", "eyes")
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
    skin = parts.material(body["skin"], "leather", "skin")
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
    for index in (range(-2, 3) if parts.smooth else (-2, 0, 2)):
        curve = {"smile": .004, "neutral": 0, "stern": -.003}[expression]
        p = surface(index*.010, jaw.z + parts.h*(.006+curve*(index/2)**2))
        if p is not None:
            mouth.append(p + Vector(parts.size(0, -.002, 0)))
    if len(mouth) >= 2:
        parts.path("Рот", mouth, .0019*parts.h, dark, "Head")


def count_digits(parts, points, meshes):
    """Счёт групп по занятым пикселям и просветам между кончиками пальцев."""
    span = points[-1] - points[1]
    axis = points[2] - parts.marks["palm" + ("L" if points[2].x > 0 else "R")]
    normal = axis.cross(span).normalized()
    depth = parts.h * .022

    def occupied(point):
        return any(obj.ray_cast(point + normal * depth, -normal, distance=2 * depth)[0] for obj in meshes)

    present = [occupied(p) for p in points]
    groups = int(present[0])
    for i in range(1, len(points)):
        separated = any(not occupied(points[i-1].lerp(points[i], t / 10)) for t in range(1, 10))
        groups += int(present[i] and (not present[i-1] or separated))
    return groups


def hands(parts, rig, body):
    """Сегменты кисти: читаемые пальцы с суставом и отведённым большим пальцем."""
    skin = parts.material(body["skin"], "leather", "skin")
    articulated = body["style"] == "mid"
    import_source = parts.sheet.get("cc0_preset")
    if import_source:
        return {side: count_digits(parts, [parts.marks[f"digit{i}{side}"] for i in range(1, 6)],
                                   [parts.body]) for side in ("L", "R")}
    held = {row["id"] for row in parts.sheet["accessories"]}
    right = bool({"sword", "staff"} & held)
    left = "bow" in held or (parts.sheet.get("bag") or {}).get("id") == "hand_bag"
    # Каждая запись: сторона, имя, начало пальца (ближе к середине ладони,
    # а не к уже заострённому концу кисти), прямое направление и угол сгиба
    # сустава (° на дистальный сегмент), чтобы палец не был идеально прямым.
    digits_layout = []
    for side in ("L", "R"):
        palm, tip = (parts.marks[key + side] for key in ("palm", "fingers"))
        axis = (tip - palm).normalized()
        spread = Vector((0, 1, 0))
        curl_dir = axis.cross(spread).normalized()
        base = palm.lerp(tip, .45)
        curling = right if side == "R" else left
        for index, (name, length) in enumerate((("Index", .066), ("Middle", .076),
                                                ("Ring", .070), ("Little", .056))):
            start = base + spread * (index - 1.5) * parts.h * .025
            bend = math.radians(45 if curling else 20)
            digits_layout.append((side, name, start, axis, curl_dir, length * parts.h, bend, .0062))
        thumb_base = base + spread * (-2.1) * parts.h * .025
        thumb_axis = (axis * .62 - spread * .78).normalized()
        thumb_curl = thumb_axis.cross(spread).normalized()
        digits_layout.append((side, "Thumb", thumb_base, thumb_axis, thumb_curl,
                              .060 * parts.h, math.radians(40 if curling else 15), .0074))
    use_rig = articulated and body.get("finger_rig")
    phalanges = ("Proximal", "Distal") if articulated else ("Digit",)
    if use_rig:
        bpy.context.view_layer.objects.active = rig
        rig.select_set(True)
        bpy.ops.object.mode_set(mode="EDIT")
        for side, name, start, axis, curl_dir, length, bend, _radius in digits_layout:
            parent = rig.data.edit_bones["Hand." + side]
            point, direction = start, axis
            for phalanx in phalanges:
                step = direction * (length / len(phalanges))
                bone = rig.data.edit_bones.new(f"{name}.{phalanx}.{side}")
                bone.head, bone.tail = point, point + step
                bone.parent = parent
                parent, point = bone, point + step
                direction = (direction * math.cos(bend) + curl_dir * math.sin(bend)).normalized()
        bpy.ops.object.mode_set(mode="OBJECT")
    points = {"L": {}, "R": {}}
    digits = {"L": [parts.body], "R": [parts.body]}
    for side, name, start, axis, curl_dir, length, bend, radius in digits_layout:
        point, direction = start, axis
        for phalanx in phalanges:
            step = direction * (length / len(phalanges))
            tail = point + step
            bone = f"{name}.{phalanx}.{side}" if use_rig else "Hand." + side
            segment_radius = parts.h * radius
            digits[side].append(parts.beam("Палец " + name, point, tail,
                                           (segment_radius, segment_radius * .82), skin, bone, 6))
            points[side][name] = tail
            direction = (direction * math.cos(bend) + curl_dir * math.sin(bend)).normalized()
            point = tail
    bpy.context.view_layer.update()
    return {side: count_digits(parts, [points[side][n] for n in ("Thumb", "Index", "Middle", "Ring", "Little")],
                               digits[side]) for side in ("L", "R")}


def demonstration(rig, names=None):
    """Два кадра сгиба для независимой проверки GLB."""
    if names is None:
        for side, sign in (("L", 1), ("R", -1)):
            thigh = rig.pose.bones["UpperLeg." + side]
            thigh.rotation_mode = "XYZ"
            for frame, angle in ((1, 0), (8, sign * .32), (16, 0)):
                thigh.rotation_euler.x = angle
                thigh.keyframe_insert("rotation_euler", frame=frame)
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
    slot_names = ["Тело"]
    if sheet.get("creature"):
        body, rig, metrics, parts, rows, bends = build_quadruped(sheet)
    else:
        assemble_body = build_cc0 if sheet.get("cc0_preset") else build_body
        body, rig, marks, metrics = assemble_body(sheet["body"], sheet["pose"])
        parts = Parts(body, marks, sheet)
        body.data.materials.append(parts.material(sheet["body"]["skin"], "leather", "skin"))
        eyes(parts)
        facial_features(parts)
        finger_counts = hands(parts, rig, sheet["body"])
        mark_slot([body], 0)
        mark_slot(parts.objects, len(slot_names))
        slot_names.append("Лицо и кисти")
        metrics["bones"] = len(rig.data.bones)
        names = {obj.name.split(".")[0] for obj in parts.objects}
        detail_budget = {}
        for key, prefix in (("head", ("Глаз", "Нос", "Рот", "Бровь", "Ухо")),
                            ("hands", ("Палец ",))):
            detail_budget[key] = sum(len(face.vertices) - 2 for obj in parts.objects
                                     if obj.name.startswith(prefix) for face in obj.data.polygons)
        if sheet.get("cc0_preset"):
            # Пальцы CC0 входят в базовую сетку. Считаем грани кисти по весам рига.
            hand_groups = {g.index for g in body.vertex_groups
                           if g.name.startswith(("Hand.", "Thumb.", "Index.", "Middle.", "Ring.", "Little."))}
            hand_vertices = {v.index for v in body.data.vertices
                             if sum(g.weight for g in v.groups if g.group in hand_groups) >= .5}
            detail_budget["hands"] = sum(len(f.vertices) - 2 for f in body.data.polygons
                                         if all(i in hand_vertices for i in f.vertices))
        metrics["anatomy"] = {"fingers": finger_counts,
                              "detail_triangles": detail_budget,
                              "face": {key: key in names for key in ("Глаз", "Нос", "Бровь", "Рот", "Ухо")}}
        rows = []
        slots = ("hair", "headwear", "torso", "cloak", "belt", "bag", "legs", "footwear", "hands")
        chosen = [sheet[key] for key in slots if sheet[key] is not None] + sheet["accessories"] + sheet.get("anatomy", [])
        for part in chosen:
            start = len(parts.objects)
            rows.append(build_part(parts, part))
            mark_slot(parts.objects[start:], len(slot_names))
            slot_names.append(part["id"])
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
            mark_slot([obj], len(slot_names))
            slot_names.append(part["id"])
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
    scene.frame_set(1)
    bpy.context.view_layer.update()
    triangles = mesh_metrics(body)
    orient = camera(scene, body)
    palette(body.data)
    scene.display.shading.color_type = "TEXTURE"
    if sheet["white_background"]:
        scene.world.color = (1, 1, 1)
    orient((1.15, -2.45, .58))
    rig.select_set(True)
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
        arm = marks["fingers"+side] - marks["palm"+side]
        direction = arm.cross(Vector((0, 1, 0))).normalized()
        if direction.x * focus.x < 0:
            direction.negate()
        scene.camera.location = focus + direction * 4
        scene.camera.rotation_euler = (focus - scene.camera.location).to_track_quat("-Z", "Y").to_euler()
        scene.camera.data.ortho_scale = parts.h*.18
    render(scene, "hands.png")
    dimensions = list(body.dimensions)
    orient((1.15, -2.45, .58))
    scene.camera.data.ortho_scale = body.dimensions.length * 1.06
    meshes = [body]
    if not sheet.get("creature") and sheet["body"]["style"] == "mid":
        meshes = export_slots(body, slot_names)
    materials = sorted({mat.name for obj in meshes for mat in obj.data.materials})
    joint_height = None if sheet.get("creature") else (
        rig.data.bones["Head"].head_local.z - rig.data.bones["Foot.L"].head_local.z)
    if joint_height is not None:
        soles = []
        for obj in meshes:
            groups = {g.index for g in obj.vertex_groups if g.name in {"Foot.L", "Foot.R", "Toes.L", "Toes.R"}}
            soles.extend((obj.matrix_world @ v.co).z for v in obj.data.vertices
                         if any(g.group in groups and g.weight > .45 for g in v.groups))
        if soles:
            rig.location.z -= min(soles)
            bpy.context.view_layer.update()
    bpy.ops.object.select_all(action="DESELECT")
    for obj in [rig, *meshes]:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = rig
    humanoid = joint_height is not None
    if humanoid:
        bake_clips(rig, scene)
    bpy.ops.wm.save_as_mainfile(filepath="/work/model.blend", compress=True)
    bpy.ops.export_scene.gltf(filepath="/work/model.glb", export_format="GLB",
                              use_selection=True, export_animations=True)
    bpy.ops.export_scene.fbx(filepath="/work/model.fbx", use_selection=True, add_leaf_bones=False,
                             axis_forward="-Z", axis_up="Y", global_scale=1.0, apply_unit_scale=True,
                             bake_anim_use_all_actions=humanoid, bake_anim_use_nla_strips=False,
                             bake_anim_simplify_factor=0, path_mode="COPY", embed_textures=True)
    imported = check_export(True)
    unity = check_unity(joint_height) if joint_height is not None else None
    checks = {
        **metrics["checks"], "part_budgets": all(row["budget_ok"] for row in rows),
        "roundtrip": imported["bones"] == metrics["bones"] and imported["triangles"] == triangles,
        "grip": all(socket.get("attached") for socket in parts.sockets.values()),
    }
    return {
        "body": metrics, "rig_quality": metrics["rig_quality"], "parts": rows,
        "grip_sockets": parts.sockets,
        "clothing": cloth,
        "unity_readiness": unity,
        "triangles": triangles, "dimensions_m": dimensions, "meshes": len(meshes), "materials": materials,
        "roundtrip": imported, "validity": {"status": "passed" if all(checks.values()) else "failed", "checks": checks},
    }


if __name__ == "__main__":
    data = json.loads(Path("/work/spec.json").read_text(encoding="utf-8"))
    result = build_character(data["spec"], data.get("generated_parts", ()))
    Path("/work/scene-report.json").write_text(json.dumps(data | result, ensure_ascii=False), encoding="utf-8")
