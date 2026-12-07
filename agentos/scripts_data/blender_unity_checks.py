"""Проверка двух экспортированных файлов после независимого импорта в Blender."""

import math

import bpy
from blender_character_clips import CLIP_SECONDS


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


def inspect_clips(rig, meshes):
    animation = rig.animation_data_create()
    tracks = list(animation.nla_tracks)
    sources = [(track.name, strip.action) for track in tracks for strip in track.strips if strip.action]
    if not sources:
        sources = [(action.name.rsplit("|", 1)[-1], action) for action in bpy.data.actions]
    for track in tracks:
        track.mute = True
    scene = bpy.context.scene
    fps = scene.render.fps / scene.render.fps_base
    soles = []
    for obj in meshes:
        groups = {g.index for g in obj.vertex_groups if g.name.startswith(("Foot.", "Toes."))}
        indices = [v.index for v in obj.data.vertices if any(g.group in groups and g.weight > .45 for g in v.groups)]
        if indices:
            soles.append((obj, indices))
    found, errors = {}, []
    for name, action in sources:
        if name not in CLIP_SECONDS or name in found:
            errors.append("Лишний клип " + action.name)
            continue
        animation.action = action
        start, end = action.frame_range
        duration = (end - start) / fps
        lowest = math.inf
        seam = 0.
        finite = True
        samples = max(1, round(end - start))
        for i in range(samples + 1):
            frame = start + (end - start) * i / samples
            scene.frame_set(math.floor(frame), subframe=frame % 1)
            graph = bpy.context.evaluated_depsgraph_get()
            pose = [n for bone in rig.pose.bones for row in bone.matrix for n in row]
            finite &= all(math.isfinite(n) for n in pose)
            if i == 0:
                first = pose
            if i == samples:
                seam = max(abs(a-b) for a, b in zip(first, pose, strict=True))
            for obj, indices in soles:
                evaluated = obj.evaluated_get(graph)
                verts = evaluated.data.vertices
                z = min((evaluated.matrix_world @ verts[j].co).z for j in indices)
                finite &= math.isfinite(z)
                lowest = min(lowest, z)
        ok = finite and abs(duration - CLIP_SECONDS[name]) <= .023 and seam < .001 and -.015 <= lowest < math.inf
        found[name] = {"duration_s": round(duration, 4), "loop_error": round(seam, 6),
                       "min_foot_z_m": round(lowest, 5) if math.isfinite(lowest) else None,
                       "finite": finite, "passed": ok}
        if not ok:
            errors.append(f"{name}: длительность {duration:.3f} с, шов {seam:.5f}, стопа {lowest:.3f} м")
    errors.extend("Потерян клип " + name for name in CLIP_SECONDS if name not in found)
    scene.frame_set(1)
    return found, errors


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
    for mat in materials:
        shader = next((node for node in mat.node_tree.nodes if node.type == "BSDF_PRINCIPLED"), None) if mat.use_nodes else None
        links = shader.inputs["Base Color"].links if shader else []
        if not any(link.from_node.type == "TEX_IMAGE" and link.from_node.image and
                   tuple(link.from_node.image.size) == (1024, 1024) for link in links):
            reasons.append("Потерян атлас baseColor: " + mat.name)
    feet = []
    for obj in meshes:
        mesh = obj.data
        if not mesh.uv_layers.active or len(mesh.uv_layers.active.data) != len(mesh.loops):
            reasons.append("Нет полного UV: " + obj.name)
        elif any(not 0 <= v <= 1 for item in mesh.uv_layers.active.data for v in item.uv):
            reasons.append("Координаты UV вне атласа: " + obj.name)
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
    clips, errors = inspect_clips(rig, meshes)
    reasons.extend(errors)
    return {"passed": not reasons, "reasons": reasons, "clips": clips, "bone_map": {v: k for k, v in names.items() if k in bones},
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
