"""Проверка двух экспортированных файлов после независимого импорта в Blender."""

import math

import bpy


def humanoid_map():
    parents = {"Hips": None, "Spine": "Hips", "Chest": "Spine", "Neck": "Chest", "Head": "Neck"}
    names = {key: key for key in parents}
    for side, prefix in (("L", "Left"), ("R", "Right")):
        for chain in (("Chest", "Shoulder", "UpperArm", "LowerArm", "Hand"),
                      ("Hips", "UpperLeg", "LowerLeg", "Foot", "Toes")):
            parent = chain[0]
            for key in chain[1:]:
                source = f"{key}.{side}"
                names[source] = prefix + key
                parents[source] = parent
                parent = source
    return names, parents


def inspect_import(height):
    scene = bpy.context.scene
    scene.frame_set(1)
    rigs = [o for o in scene.objects if o.type == "ARMATURE"]
    if len(rigs) != 1:
        return {"passed": False, "reasons": ["Требуется один скелет"]}
    rig = rigs[0]
    shapes = {b.custom_shape for b in rig.pose.bones if b.custom_shape}
    meshes = [o for o in scene.objects if o.type == "MESH" and o not in shapes]
    names, parents = humanoid_map()
    bones = rig.data.bones
    missing = [name for name in names if name not in bones]
    hierarchy = [name for name, parent in parents.items() if name in bones and
                 (bones[name].parent.name if bones[name].parent else None) != parent]
    reasons = []
    if missing:
        reasons.append("Отсутствуют кости: " + ", ".join(missing))
    if hierarchy:
        reasons.append("Неверный родитель: " + ", ".join(hierarchy))
    if not meshes or any(obj.type not in {"ARMATURE", "MESH"} for obj in scene.objects):
        reasons.append("Лишние объекты или нет игровой сетки")
    materials = {mat for obj in meshes for mat in obj.data.materials if mat}
    if not 1 <= len(materials) <= 3:
        reasons.append("Количество материалов вне диапазона 1–3")
    feet = []
    for obj in meshes:
        mesh = obj.data
        if not mesh.uv_layers.active or len(mesh.uv_layers.active.data) != len(mesh.loops):
            reasons.append("Нет полного UV: " + obj.name)
        if any(not math.isfinite(v.normal.length) or v.normal.length < .99 for v in mesh.vertices):
            reasons.append("Некорректные нормали: " + obj.name)
        groups = {g.index for g in obj.vertex_groups if g.name in ("Foot.L", "Foot.R", "Toes.L", "Toes.R")}
        feet.extend((obj.matrix_world @ v.co).z for v in mesh.vertices
                    if any(g.group in groups and g.weight > .45 for g in v.groups))
    floor = min(feet, default=None)
    if floor is None or abs(floor) > .015:
        reasons.append("Стопы дальше 15 мм от нуля или потеряны веса стоп")
    measured = None
    if not missing:
        def head(name):
            return rig.matrix_world @ bones[name].head_local

        # Длина последней кости меняется при импорте FBX. Берём расстояние между суставами.
        measured = head("Head").z - (head("Foot.L").z + head("Foot.R").z) / 2
        if abs(measured - height) > .01:
            reasons.append("Масштаб скелета после импорта отличается более чем на 1 см")
        if (head("Head").z <= head("Hips").z or head("Hand.L").x <= head("Hand.R").x or
                head("Toes.L").y >= head("Foot.L").y):
            reasons.append("Ориентация верха, сторон или направления стоп нарушена")
    return {"passed": not reasons, "reasons": reasons, "bone_map": {v: k for k, v in names.items() if k in bones},
            "foot_z_m": floor, "joint_height_m": measured, "materials": len(materials), "meshes": len(meshes)}


def check_unity(height):
    results = {"glb": inspect_import(height)}
    try:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.fbx(filepath="/work/model.fbx")
        results["fbx"] = inspect_import(height)
    except (RuntimeError, ValueError) as exc:
        results["fbx"] = {"passed": False, "reasons": ["Ошибка импорта FBX: " + str(exc)]}
    reasons = [f"{kind.upper()}: {reason}" for kind, row in results.items() for reason in row["reasons"]]
    return {"passed": not reasons, "reasons": reasons, "formats": results}
