"""Параметрический гуманоид. Выполняется Blender внутри agentos-sandbox:3d-assets."""

import json
import math
from pathlib import Path

import bpy
from character_finish import deformation_test, mesh_stats
from mathutils import Vector
from mathutils.kdtree import KDTree

BUDGETS = {"low": (600, 2500), "mid": (3000, 12000)}
BODY_WIDTHS = {"slim": .86, "balanced": 1., "stocky": 1.18, "heavy": 1.34, "tall": .94, "feminine": .92}


# Плечи, высота таза, глубина груди, ширина бёдер, высота в головах.
PROPORTIONS = {
    "slim": (.92, .55, .91, .88, 7.1),
    "balanced": (1., .51, 1., 1., 6.7),
    "stocky": (1.02, .49, 1.07, 1.04, 6.5),
    "heavy": (1.09, .48, 1.16, 1.08, 6.4),
    "tall": (.94, .56, .92, .94, 7.25),
    "feminine": (.94, .54, .94, 1.22, 6.85),
    "dwarf": (1.07, .42, 1.08, 1.08, 5.55),
    "elf": (.94, .57, .90, .90, 7.2),
    "orc": (1.13, .47, 1.14, 1.06, 6.35),
    "child": (.88, .405, .95, 1.01, 4.45),
}


def skeleton_layout(body, pose):
    """Граф Skin и анатомические ориентиры в единицах роста."""
    width = BODY_WIDTHS[body["build"]]
    head = body["head_scale"]
    limb = body["limb_scale"] * (1.05 if body["build"] == "tall" else 1)
    chibi = body["chibi"]
    profile = body.get("species", "human")
    shoulder_width, pelvis, chest_depth, hips_width, heads = PROPORTIONS.get(profile, PROPORTIONS[body["build"]])
    if body.get("chunky"):
        shoulder_width, pelvis, chest_depth, hips_width, heads = PROPORTIONS["balanced"]
    hip = (.425 if chibi and profile != "child" else pelvis) + .20 * (limb - 1)
    head_ratio = (4.45 / head if profile == "child" else
                  min(3.93, max(3.05, 3.5 / head)) if chibi else heads / head)
    chin = 1 - 1 / head_ratio
    shoulder = chin - (.052 if chibi else .068)
    nodes = {}
    links = []

    def node(name, x, y, z, radius, depth, parent=None):
        nodes[name] = (Vector((x, y, z)), (radius, depth))
        if parent:
            links.append((parent, name))

    node("hip", 0, .013, hip, .097 * width * hips_width, .067 * width)
    node("waist", 0, .009, hip + (shoulder - hip) * .31, .079 * width, .064 * width, "hip")
    node("chest", 0, 0, shoulder - .055, .128 * width, .080 * width * chest_depth, "waist")
    node("collar", 0, 0, shoulder, .075 * width, .054 * width, "chest")
    node("neck", 0, 0, chin + .008, .035 * head, .036 * head, "collar")
    cranium = (.103 if chibi else .062) * head
    node("jaw", 0, -.011, chin + (.036 if chibi else .034) * head, cranium * (1.0 if profile == "orc" else .75), cranium * .95, "neck")
    node("brow", 0, -.005, chin + (1 - chin) * .55, cranium, cranium * 1.18, "jaw")
    node("crown", 0, .003, 1 - .031 * head, cranium * .83, cranium * .97, "brow")
    node("tip", 0, .009, 1 - .007 * head, cranium * .39, cranium * .45, "crown")
    bones = {
        "Hips": ("hip", "waist", None), "Spine": ("waist", "chest", "Hips"),
        "Chest": ("chest", "collar", "Spine"), "Neck": ("collar", "neck", "Chest"),
        "Head": ("neck", "tip", "Neck"),
    }
    arm_angle = math.radians({"T": 0, "A": 52.6, "idle": 70}[pose])
    knee = .085 + (hip - .085) * .51
    for side, sign in (("L", 1), ("R", -1)):
        def sided(name, x, y, z, r, ry, parent, side=side, sign=sign):
            parent_name = parent if parent in {"hip", "collar"} else parent + side
            node(name + side, x * sign, y, z, r, ry, parent_name)

        sx = .142 * width * shoulder_width
        sided("shoulder", sx, .0, shoulder - .025, .055 * width, .052 * width, "collar")
        for name, length, radius, depth, parent in (
            ("elbow", .145, .035, .039, "shoulder"),
            ("forearm", .212, .036, .040, "elbow"),
            ("wrist", .279, .022, .024, "forearm"),
            ("palm", .315, .033, .024, "wrist"),
            ("fingers", .359, .021, .015, "palm"),
        ):
            distance = length * limb * (.82 if chibi else 1)
            sided(name, sx + distance * math.cos(arm_angle), -.012, shoulder - .025 - distance * math.sin(arm_angle),
                  radius * width, depth * width, parent)
        sided("thigh", .066 * width, .012, hip - .086, .056 * width, .059 * width, "hip")
        sided("knee", .069 * width, -.011, knee, .038 * width, .042 * width, "thigh")
        sided("calf", .070 * width, .014, .161, .047 * width, .052 * width, "knee")
        sided("ankle", .072 * width, .011, .065, .026 * width, .028 * width, "calf")
        sided("ball", .074 * width, -.053, .034, .035 * width, .028, "ankle")
        sided("toe", .074 * width, -.087, .027, .026 * width, .018, "ball")
        collar = "collar"
        bones.update({
            "Shoulder." + side: (collar, "shoulder" + side, "Chest"),
            "UpperArm." + side: ("shoulder" + side, "elbow" + side, "Shoulder." + side),
            "LowerArm." + side: ("elbow" + side, "wrist" + side, "UpperArm." + side),
            "Hand." + side: ("wrist" + side, "fingers" + side, "LowerArm." + side),
            "UpperLeg." + side: ("hip_" + side, "knee" + side, "Hips"),
            "LowerLeg." + side: ("knee" + side, "ankle" + side, "UpperLeg." + side),
            "Foot." + side: ("ankle" + side, "ball" + side, "LowerLeg." + side),
            "Toes." + side: ("ball" + side, "toe" + side, "Foot." + side),
        })
    return nodes, links, bones


def skin_mesh(nodes, links, style):
    vertices = list(nodes)
    index = {name: i for i, name in enumerate(vertices)}
    mesh = bpy.data.meshes.new("Единая поверхность тела")
    mesh.from_pydata([nodes[name][0] for name in vertices], [(index[a], index[b]) for a, b in links], [])
    obj = bpy.data.objects.new("Тело", mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    modifier = obj.modifiers.new("Оболочка скелетного графа", "SKIN")
    modifier.use_x_symmetry = True
    skin = mesh.skin_vertices[0].data
    for name, i in index.items():
        skin[i].radius = nodes[name][1]
    skin[index["hip"]].use_root = True
    bpy.ops.object.modifier_apply(modifier=modifier.name)
    mesh.calc_loop_triangles()
    base_faces = len(mesh.loop_triangles)
    minimum, maximum = BUDGETS[style]
    levels = 0
    while base_faces * 4**levels < minimum:
        levels += 1
    smooth = obj.modifiers.new("Сглаживание узлов", "SUBSURF")
    smooth.levels = levels
    bpy.ops.object.modifier_apply(modifier=smooth.name)
    mesh.calc_loop_triangles()
    if len(mesh.loop_triangles) > maximum:
        decimate = obj.modifiers.new("Бюджет сетки", "DECIMATE")
        decimate.use_symmetry = True
        decimate.symmetry_axis = "X"
        decimate.ratio = (maximum - 40) / len(mesh.loop_triangles)
        bpy.ops.object.modifier_apply(modifier=decimate.name)
    for face in mesh.polygons:
        face.use_smooth = style == "mid"
    return obj


def armature(obj, landmarks, bones):
    data = bpy.data.armatures.new("Гуманоид")
    rig = bpy.data.objects.new("Гуманоид", data)
    bpy.context.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    rig.show_in_front = True
    bpy.ops.object.mode_set(mode="EDIT")
    for name, (root, tip, parent) in bones.items():
        bone = data.edit_bones.new(name)
        bone.head, bone.tail = landmarks[root], landmarks[tip]
        if parent:
            bone.parent = data.edit_bones[parent]
            bone.use_connect = (bone.head - bone.parent.tail).length < 1e-6
    bpy.ops.object.mode_set(mode="OBJECT")
    rig.select_set(True)
    obj.select_set(True)
    bpy.ops.object.parent_set(type="ARMATURE_AUTO")
    normalize_weights(obj, rig)
    return rig


def normalize_weights(obj, rig):
    """Очистить веса Blender и восстановить вершины, не получившие авто-веса."""
    groups = {group.index: group for group in obj.vertex_groups}
    if not groups:
        groups = {i: obj.vertex_groups.new(name=bone.name) for i, bone in enumerate(rig.data.bones)}
    for vertex in obj.data.vertices:
        ordered = sorted(((item.group, item.weight) for item in vertex.groups if item.weight > .0001),
                         key=lambda item: item[1], reverse=True)[:4]
        for old_group in [item.group for item in vertex.groups]:
            groups[old_group].remove([vertex.index])
        if not ordered:
            def distance(group, vertex=vertex):
                bone = rig.data.bones[group.name]
                vector = bone.tail_local - bone.head_local
                along = (vertex.co - bone.head_local).dot(vector) / vector.length_squared
                return (vertex.co - bone.head_local - min(1, max(0, along)) * vector).length
            group = min(groups.values(), key=distance)
            ordered = [(group.index, 1)]
        total = sum(weight for _, weight in ordered)
        for group, weight in ordered:
            groups[group].add([vertex.index], weight / total, "REPLACE")


def body_metrics(obj, rig, marks, body, pose, limits=None):
    limits = limits or {}
    stats = mesh_stats(obj)
    height = stats["bbox"]["max"][2] - stats["bbox"]["min"][2]
    tree = KDTree(len(obj.data.vertices))
    for vertex in obj.data.vertices:
        tree.insert(vertex.co, vertex.index)
    tree.balance()
    asymmetry = max(tree.find(Vector((-v.co.x, v.co.y, v.co.z)))[2] for v in obj.data.vertices) / height
    ratio = height / (stats["bbox"]["max"][2] - marks["chin"].z)
    bends = {f"Lower{limb}.{side}": (0, math.pi / 4) for limb in ("Arm", "Leg") for side in ("L", "R")}
    suspicious_fraction = limits.get("suspicious_fraction", .05)
    deformation = deformation_test(obj, rig, bends, stretch_limit=limits.get("stretch", 2.0),
                                   suspicious_fraction=suspicious_fraction)
    for name in bends:
        rig.pose.bones[name].rotation_euler = (0, 0, 0)
    bpy.context.view_layer.update()
    min_tri, max_tri = limits.get("triangles", BUDGETS[body["style"]])
    head_bounds = (3, 4) if body["chibi"] else (5, 6) if body.get("chunky") else (5.5, 8)
    if body.get("species") == "child":
        head_bounds = (4, 5)
    min_heads, max_heads = limits.get("heads", head_bounds)
    arm_angles = [math.degrees((marks["elbow" + side] - marks["shoulder" + side]).angle(Vector((0, 0, -1))))
                  for side in ("L", "R")]
    checks = {
        "closed_shell": stats["shells"] == 1 and stats["watertight"],
        "height": abs(height - body["height_m"]) < .0001,
        "head_ratio": min_heads <= ratio <= max_heads,
        "arm_pose": all(32 <= angle <= 43 if pose == "A" else 17 <= angle <= 25 if pose == "idle" else 85 <= angle <= 95 for angle in arm_angles),
        "symmetry": asymmetry < limits.get("symmetry", .02),
        "triangle_budget": min_tri <= stats["triangles"] <= max_tri,
        "deformation": deformation["status"] == "ok" and (
            deformation["suspicious_vertices"] <= max(1, int(len(obj.data.vertices) * suspicious_fraction))
        ),
    }
    return stats | {
        "height_m": round(height, 6), "heads": round(ratio, 3), "symmetry_error": round(asymmetry, 6),
        "upper_arm_degrees_from_vertical": [round(angle, 2) for angle in arm_angles],
        "proportions": {"shoulders_to_height": round((marks["shoulderL"] - marks["shoulderR"]).length / height, 4),
                        "legs_to_height": round(marks["hip"].z / height, 4), "head_to_height": round(1 / ratio, 4)},
        "bones": len(rig.data.bones), "max_influences": max(len(v.groups) for v in obj.data.vertices),
        "weight_error": max(abs(1 - sum(g.weight for g in v.groups)) for v in obj.data.vertices),
        "rig_quality": deformation, "checks": checks, "valid": all(checks.values()),
    }


def build_body(body, pose, limits=None):
    nodes, links, bones = skeleton_layout(body, pose)
    obj = skin_mesh(nodes, links, body["style"])
    bottom, top = (fn(v.co.z for v in obj.data.vertices) for fn in (min, max))
    scale = body["height_m"] / (top - bottom)
    for vertex in obj.data.vertices:
        vertex.co.z -= bottom
        vertex.co *= scale
    marks = {name: (point - Vector((0, 0, bottom))) * scale for name, (point, _) in nodes.items()}
    marks["chin"] = marks["neck"] - Vector((0, 0, .008 * scale))
    for side, sign in (("L", 1), ("R", -1)):
        marks["hip_" + side] = marks["hip"] + Vector((sign * .058 * scale, 0, -.022 * scale))
    obj.data.update()
    rig = armature(obj, marks, bones)
    metrics = body_metrics(obj, rig, marks, body, pose, limits)
    return obj, rig, marks, metrics


def main():
    spec = json.loads(Path("/work/body.json").read_text(encoding="utf-8"))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _obj, _rig, _marks, metrics = build_body(spec["body"], spec["pose"], spec.get("limits"))
    Path("/work/body-report.json").write_text(json.dumps(metrics, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
