"""Общий Skin-граф четвероногих. Выполняется внутри Blender."""

import bpy
from character_body import BUDGETS, armature, skin_mesh
from character_finish import deformation_test, mesh_stats
from character_parts import ORIGINAL, Parts
from mathutils import Vector
from mathutils.kdtree import KDTree

PRESETS = {
    "fox": (.52, .37, .92, "#AD542A"),
    "wolf": (.83, .48, 1.08, "#6D6871"),
    "cat": (.38, .33, .85, "#665349"),
    "horse": (1.65, .58, 1.18, "#794B34"),
}


def layout(species):
    height, width, length, _ = PRESETS[species]
    points, links, bones = {}, [], {}

    def node(name, x, y, z, radius, depth, parent=None):
        points[name] = (Vector((x, y*length, z))*height, (radius*width*height, depth*height))
        if parent:
            links.append((parent, name))

    node("hip", 0, .31, .63, .35, .15)
    node("spine", 0, 0, .66, .44, .16, "hip")
    node("chest", 0, -.31, .67, .39, .16, "spine")
    node("neck", 0, -.48, .86, .24, .09, "chest")
    node("head", 0, -.60, .98, .30, .105, "neck")
    node("muzzle", 0, -.76, .935 if species == "horse" else .92, .19, .068, "head")
    bones.update(Hips=("hip", "spine", None), Spine=("spine", "chest", "Hips"),
                 Neck=("chest", "neck", "Spine"), Head=("neck", "muzzle", "Neck"))
    for label, anchor, y in (("Front", "chest", -.34), ("Rear", "hip", .33)):
        for side, sign in (("L", 1), ("R", -1)):
            stem = label + "." + side
            x = sign * width * .30
            node(stem, x, y, .58, .10, .082, anchor)
            node(stem+"k", x, y+.03, .36, .073, .056, stem)
            node(stem+"a", x, y+.047, .135, .059, .035, stem+"k")
            node(stem+"f", x, y-.002, .060, .076, .046, stem+"a")
            parent = "Spine" if label == "Front" else "Hips"
            bones[stem] = (stem, stem+"k", parent)
            bones[stem+"k"] = (stem+"k", stem+"a", stem)
            bones[stem+"a"] = (stem+"a", stem+"f", stem+"k")
    return points, links, bones


def build_quadruped(sheet):
    species = sheet["creature"]
    height, width, length, color = PRESETS[species]
    style = sheet["body"]["style"]
    nodes, links, bones = layout(species)
    obj = skin_mesh(nodes, links, style)
    minimum = min(v.co.z for v in obj.data.vertices)
    scale = height / (max(v.co.z for v in obj.data.vertices)-minimum)
    offset = Vector((0, 0, minimum))
    for vertex in obj.data.vertices:
        vertex.co = (vertex.co-offset)*scale
    obj.data.update()
    marks = {name: (point-offset)*scale for name, (point, _) in nodes.items()}
    rig = armature(obj, marks, bones)
    bends = {name: (0, .52) for name in bones if name.endswith("k")}
    rig_quality = deformation_test(obj, rig, bends)
    for name in bends:
        rig.pose.bones[name].rotation_euler = (0, 0, 0)
    bpy.context.view_layer.update()
    stats = mesh_stats(obj)
    tree = KDTree(len(obj.data.vertices))
    for vertex in obj.data.vertices:
        tree.insert(vertex.co, vertex.index)
    tree.balance()
    symmetry = max(tree.find((-v.co.x, v.co.y, v.co.z))[2] for v in obj.data.vertices)/height
    lo, hi = BUDGETS[style]
    checks = {"closed_shell": stats["shells"] == 1 and stats["watertight"], "symmetry": symmetry < .02,
              "triangle_budget": lo <= stats["triangles"] <= hi, "deformation": rig_quality["status"] == "ok"}
    metrics = stats | {"height_m": height, "bones": len(bones), "symmetry_error": round(symmetry, 6),
                       "rig_quality": rig_quality, "checks": checks, "valid": all(checks.values())}
    sheet = sheet | {"body": sheet["body"] | {"height_m": height}}
    parts = Parts(obj, marks, sheet)
    skin = parts.material(color, "leather")
    obj.data.materials.append(skin)
    for side in (-1, 1):
        anchor = marks["head"] + Vector((side*width*height*.21, .025*height, .015*height))
        tip = anchor + Vector((side*width*height*.14, .028*height, (.20 if species == "fox" else .14)*height))
        parts.beam("Ухо", anchor, tip, (.040*height, .004*height), skin, "Head", 6)
    tail = [marks["hip"] + Vector((0, y*length*height, z*height)) for y, z in
            ((.04, .014), (.23, -.007), (.42, -.14), (.55 if species != "cat" else .72, -.10))]
    parts.path("Хвост", tail, (.04 if species == "fox" else .026)*height, skin, "Hips")
    tail_length = {"fox": .57, "wolf": .48, "cat": .62, "horse": .34}[species]
    root = marks["hip"]
    parts.path("Хвост", [root + Vector((0, height*y, height*z)) for y,z in
               ((.07,.013), (tail_length*.50,.045), (tail_length,-.10))],
               height*(.046 if species == "fox" else .021), skin, "Hips")
    records = []
    if sheet.get("creature_gear"):
        saddle = sheet["creature_gear"] == "saddle"
        mat = parts.material("#4E3021" if saddle else "#687887", "leather" if saddle else "metal")
        center = (marks["hip"]+marks["chest"])*.5
        center.z += height*.145
        gear = parts.oval("Седло" if saddle else "Бронежилет", center,
                   (height*width*.37, height*.24, height*.075), mat, "Spine")
        count = sum(len(face.vertices)-2 for face in gear.data.polygons)
        records.append({"id": sheet["creature_gear"], "budget_ok": 0 < count <= 260, "triangles": count,
                        "material": mat.name, "license": ORIGINAL})
    return obj, rig, metrics, parts, records, bends
