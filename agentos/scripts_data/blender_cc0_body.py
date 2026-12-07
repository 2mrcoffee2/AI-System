"""Импорт геометрии MakeHuman CC0 и веса на костях конструктора."""

from pathlib import Path

import bmesh
import bpy
from character_body import armature, body_metrics, skeleton_layout
from mathutils import Vector


def read_source(root):
    vertices, groups = [], {}
    current = ""
    for line in (root / "cc0-body.obj").read_text().splitlines():
        if not line.strip():
            continue
        code, *values = line.split()
        if code == "v":
            vertices.append(Vector(map(float, values[:3])))
        elif code == "g":
            current = values[0]
        elif code == "f":
            groups.setdefault(current, []).append([int(value.split("/")[0]) - 1 for value in values])
    for line in (root / "cc0-body.target").read_text().splitlines():
        if line and not line.startswith("#"):
            index, *delta = line.split()
            vertices[int(index)] += Vector(map(float, delta))
    return vertices, groups


def build_cc0(body, pose):
    vertices, groups = read_source(Path("/work"))
    positions = sorted({index for face in groups["body"] for index in face})
    origin = min(vertices[index].y for index in positions)
    factor = body["height_m"] / (max(vertices[index].y for index in positions) - origin)

    def convert(vertex):
        return factor * Vector((vertex.x, -vertex.z, vertex.y - origin))

    def joint(name):
        indexes = {index for face in groups["joint-" + name] for index in face}
        return convert(sum((vertices[i] for i in indexes), Vector((0, 0, 0))) / len(indexes))

    nodes, _, bones = skeleton_layout(body, pose)
    marks = {name: point * body["height_m"] for name, (point, _) in nodes.items()}
    marks.update({key: joint(name) for key, name in (
        ("hip", "pelvis"), ("waist", "spine-1"), ("chest", "spine-3"), ("collar", "spine-4"),
        ("neck", "neck"), ("jaw", "jaw"), ("brow", "head-2"))})
    marks["chin"] = joint("mouth") - Vector((0, 0, .034 * body["height_m"]))
    marks["brow"] = (joint("l-eye") + joint("r-eye")) / 2
    for side in ("L", "R"):
        for digit in range(1, 6):
            near = joint(f"{side.lower()}-finger-{digit}-3")
            tip = joint(f"{side.lower()}-finger-{digit}-4")
            marks[f"digit{digit}{side}"] = near.lerp(tip, .65)
            if body.get("finger_rig") and body["style"] == "mid":
                parent = "Hand." + side
                finger = ("Thumb", "Index", "Middle", "Ring", "Little")[digit-1]
                for level in range(1, 5):
                    marks[f"{finger}{level}{side}"] = joint(f"{side.lower()}-finger-{digit}-{level}")
                for level, section in enumerate(("Proximal", "Intermediate", "Distal"), 1):
                    name = f"{finger}.{section}.{side}"
                    bones[name] = (f"{finger}{level}{side}", f"{finger}{level+1}{side}", parent)
                    parent = name
        for key, name in (("shoulder", "shoulder"), ("elbow", "elbow"), ("wrist", "hand"),
                          ("palm", "hand-3"), ("fingers", "finger-3-3"), ("hip_", "upper-leg"),
                          ("knee", "knee"), ("ankle", "ankle"), ("ball", "foot-2"), ("toe", "toe-1-2")):
            marks[key + side] = joint(side.lower() + "-" + name)
    remap = {original: index for index, original in enumerate(positions)}
    mesh = bpy.data.meshes.new("MakeHuman CC0")
    mesh.from_pydata([convert(vertices[index]) for index in positions], [],
                     [[remap[index] for index in face] for face in groups["body"]])
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.holes_fill(bm, edges=[edge for edge in bm.edges if edge.is_boundary], sides=0)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new("MakeHuman CC0", mesh)
    bpy.context.collection.objects.link(obj)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    mesh.calc_loop_triangles()
    budget = 8900 if body["style"] == "mid" else 1650
    if len(mesh.loop_triangles) > budget:
        modifier = obj.modifiers.new("Бюджет CC0", "DECIMATE")
        modifier.ratio = budget / len(mesh.loop_triangles)
        modifier.use_symmetry = True
        bpy.ops.object.modifier_apply(modifier=modifier.name)
    for polygon in obj.data.polygons:
        polygon.use_smooth = body["style"] == "mid"
    bottom = min(vertex.co.z for vertex in obj.data.vertices)
    top = max(vertex.co.z for vertex in obj.data.vertices)
    vertical = body["height_m"] / (top - bottom)
    for point in [*(vertex.co for vertex in obj.data.vertices), *marks.values()]:
        point.z = (point.z - bottom) * vertical
    obj.data.update()
    rig = armature(obj, marks, bones)
    metrics = body_metrics(obj, rig, marks, body, pose, {"heads": (3, 9), "triangles": (1000, 12000)})
    return obj, rig, marks, metrics | {"source": "MakeHuman CC0", "source_pose": "asset_rest"}
