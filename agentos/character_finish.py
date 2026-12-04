"""Доводка любой сетки персонажа (H.4). Этот модуль запускается только в контейнере
agentos-sandbox:3d-assets, по образцу blender_asset.py: хост не импортирует bpy."""

import json
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector
from mathutils.kdtree import KDTree

sys.path.insert(0, "/work")

# H.4: 12 костей, тот же шаблон, что в blender_asset.py::Builder.rig — только
# ориентиры оценены по пропорциям bbox/силуэта, а не заданы спецификацией.
BONE_PROPORTIONS = {
    "root": (0.0, 0.08, None),
    "pelvis": (0.08, 0.50, "root"),
    "chest": (0.50, 0.82, "pelvis"),
    "head": (0.82, 1.0, "chest"),
}
LIMB_PROPORTIONS = {
    "upper_arm": (0.82, 0.60, "chest"),
    "forearm": (0.60, 0.40, "upper_arm"),
    "thigh": (0.50, 0.27, "pelvis"),
    "shin": (0.27, 0.0, "thigh"),
}
# Углы сгиба для теста деформации (H.4): локти и колени на 45°.
BEND_BONES = {"forearm.L": (1, 0.785), "forearm.R": (1, -0.785),
              "shin.L": (0, 0.785), "shin.R": (0, 0.785)}


def import_mesh(path: str) -> None:
    suffix = Path(path).suffix.lower()
    if suffix in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=path)
    elif suffix == ".obj":
        bpy.ops.wm.obj_import(filepath=path)
    elif suffix == ".ply":
        bpy.ops.wm.ply_import(filepath=path)
    else:
        raise ValueError(f"Неподдерживаемый формат входной сетки: {suffix}")


def join_meshes() -> "bpy.types.Object":
    meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    if not meshes:
        raise ValueError("Импорт не дал ни одной сетки")
    bpy.ops.object.select_all(action="DESELECT")
    for obj in meshes:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    # H.4: единая ось — любой скрытый поворот/масштаб объекта запекается в саму сетку.
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    if len(meshes) > 1:
        bpy.ops.object.join()
    return bpy.context.object


def mesh_stats(obj) -> dict:
    """Треугольники, число отдельных оболочек, замкнутость (без открытых ребёр)."""
    mesh = obj.data
    mesh.calc_loop_triangles()
    triangles = len(mesh.loop_triangles)
    bm = bmesh.new()
    bm.from_mesh(mesh)
    islands = _count_islands(bm)
    open_edges = sum(1 for e in bm.edges if len(e.link_faces) != 2)
    bm.free()
    corners = [obj.matrix_world @ Vector(v) for v in obj.bound_box]
    bbox = {"min": [min(c[i] for c in corners) for i in range(3)],
            "max": [max(c[i] for c in corners) for i in range(3)]}
    return {"triangles": triangles, "shells": islands, "watertight": open_edges == 0,
            "open_edges": open_edges, "bbox": bbox}


def _count_islands(bm) -> int:
    seen = set()
    islands = 0
    for seed in bm.verts:
        if seed.index in seen:
            continue
        islands += 1
        stack = [seed]
        while stack:
            v = stack.pop()
            if v.index in seen:
                continue
            seen.add(v.index)
            for e in v.link_edges:
                other = e.other_vert(v)
                if other.index not in seen:
                    stack.append(other)
    return islands


def remove_small_shells(obj, min_fraction: float = 0.01) -> tuple["bpy.types.Object", int]:
    """Удалить отдельные куски мельче min_fraction от объёма общего bbox.

    Возвращает (итоговый объект, число удалённых кусков) — после разделения и
    повторного join исходная ссылка obj может перестать быть объектом сцены.
    """
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.separate(type="LOOSE")
    bpy.ops.object.mode_set(mode="OBJECT")
    pieces = [o for o in bpy.context.selected_objects if o.type == "MESH"]
    if len(pieces) <= 1:
        return pieces[0] if pieces else obj, 0
    volumes = []
    for piece in pieces:
        corners = [piece.matrix_world @ Vector(v) for v in piece.bound_box]
        size = [max(c[i] for c in corners) - min(c[i] for c in corners) for i in range(3)]
        volumes.append(max(size[0] * size[1] * size[2], 1e-9))
    total = sum(volumes)
    removed = 0
    survivors = []
    for piece, volume in zip(pieces, volumes):
        if volume / total < min_fraction and len(pieces) - removed > 1:
            bpy.data.objects.remove(piece, do_unlink=True)
            removed += 1
        else:
            survivors.append(piece)
    bpy.ops.object.select_all(action="DESELECT")
    for piece in survivors:
        piece.select_set(True)
    bpy.context.view_layer.objects.active = survivors[0]
    if len(survivors) > 1:
        bpy.ops.object.join()
    return bpy.context.object, removed


def clean_geometry(obj, merge_distance: float = 0.0005) -> None:
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.remove_doubles(threshold=merge_distance)
    bpy.ops.mesh.normals_make_consistent(inside=False)
    bpy.ops.mesh.fill_holes(sides=0)
    bpy.ops.object.mode_set(mode="OBJECT")


def ground_and_scale(obj, height_m: float | None) -> None:
    mesh = obj.data
    ground = min((obj.matrix_world @ v.co).z for v in mesh.vertices)
    for v in mesh.vertices:
        v.co.z -= ground
    mesh.update()
    if height_m:
        current = max(v.co.z for v in mesh.vertices)
        if current > 1e-6:
            scale = height_m / current
            for v in mesh.vertices:
                v.co *= scale
            mesh.update()


def decimate_preserving_silhouette(obj, target_triangles: int) -> None:
    mesh = obj.data
    mesh.calc_loop_triangles()
    current = len(mesh.loop_triangles)
    if current <= target_triangles or target_triangles <= 0:
        return
    ratio = max(0.01, min(1.0, target_triangles / current))
    modifier = obj.modifiers.new("Децимация", "DECIMATE")
    modifier.ratio = ratio
    modifier.use_collapse_triangulate = True
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier=modifier.name)


def single_material(obj) -> None:
    """Один материал/слой цветов вершин: лишние слоты и VCol-слои убираются, первый сохраняется."""
    mesh = obj.data
    if len(mesh.materials) > 1:
        keep = mesh.materials[0]
        mesh.materials.clear()
        mesh.materials.append(keep)
        for poly in mesh.polygons:
            poly.material_index = 0
    while len(mesh.color_attributes) > 1:
        mesh.color_attributes.remove(mesh.color_attributes[-1])


def estimate_landmarks(height: float) -> dict:
    """Ориентиры по пропорциям bbox (H.4): без skeleton-детектора, грубая оценка."""
    return {name: {"z": lo * height if name != "root" else 0.0, "parent": parent}
            for name, (lo, _hi, parent) in BONE_PROPORTIONS.items()}


def build_rig(obj, bbox_height: float, width: float) -> "bpy.types.Object":
    """Шаблонный скелет (12 костей), как в blender_asset.py::Builder.rig, по оценённым ориентирам."""
    data = bpy.data.armatures.new("Скелет")
    rig = bpy.data.objects.new("Скелет", data)
    bpy.context.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    for name, (lo, hi, parent) in BONE_PROPORTIONS.items():
        bone = data.edit_bones.new(name)
        bone.head = Vector((0, 0, lo * bbox_height))
        bone.tail = Vector((0, 0, hi * bbox_height))
        if parent:
            bone.parent = data.edit_bones[parent]
    for base, (hi, lo, parent) in LIMB_PROPORTIONS.items():
        for sign, suffix in ((-1, ".L"), (1, ".R")):
            bone = data.edit_bones.new(base + suffix)
            x = sign * width * 0.2
            bone.head = Vector((x, 0, hi * bbox_height))
            bone.tail = Vector((x, 0, lo * bbox_height))
            bone.parent = data.edit_bones[parent + suffix] if parent + suffix in data.edit_bones \
                else data.edit_bones[parent]
    bpy.ops.object.mode_set(mode="OBJECT")
    obj.select_set(True)
    rig.select_set(True)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.parent_set(type="ARMATURE_AUTO")
    return rig


def deformation_test(obj, rig, bends=None, *, stretch_limit=2.0, suspicious_fraction=0.05) -> dict:
    """Согнуть локти/колени на 45°, померить максимальное растяжение рёбер (H.4)."""
    mesh = obj.data
    edges = [(e.vertices[0], e.vertices[1]) for e in mesh.edges]
    depsgraph = bpy.context.evaluated_depsgraph_get()
    before = [v.co.copy() for v in obj.evaluated_get(depsgraph).data.vertices]
    before_lengths = [(before[a] - before[b]).length for a, b in edges]
    for bone_name, (axis, angle) in (BEND_BONES if bends is None else bends).items():
        if bone_name not in rig.pose.bones:
            continue
        bone = rig.pose.bones[bone_name]
        bone.rotation_mode = "XYZ"
        bone.rotation_euler[axis] = angle
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    after = [v.co.copy() for v in obj.evaluated_get(depsgraph).data.vertices]
    after_lengths = [(after[a] - after[b]).length for a, b in edges]
    stretch = [a / b if b > 1e-9 else 1.0 for a, b in zip(after_lengths, before_lengths)]
    max_stretch = max(stretch) if stretch else 1.0
    suspicious = [edge for edge, ratio in zip(edges, stretch, strict=True) if ratio > 1.5 or ratio < 0.5]
    affected_vertices = {vertex for edge in suspicious for vertex in edge}
    reasons = []
    if max_stretch > stretch_limit:
        reasons.append(f"растяжение ребра ×{max_stretch:.2f} превышает ×{stretch_limit:g}")
    if len(suspicious) > max(1, int(len(edges) * suspicious_fraction)):
        reasons.append(f"{len(suspicious)} рёбер с подозрительным растяжением из {len(edges)}")
    unweighted = sum(1 for v in mesh.vertices if not v.groups)
    if unweighted:
        reasons.append(f"{unweighted} вершин без весов")
    if unweighted > len(mesh.vertices) // 2:
        status = "failed"
    elif reasons:
        status = "suspect"
    else:
        status = "ok"
    return {"status": status, "reasons": reasons, "max_edge_stretch": round(max_stretch, 4),
            "suspicious_edges": len(suspicious), "suspicious_vertices": len(affected_vertices),
            "unweighted_vertices": unweighted}


def bilateral_fit(obj, bbox):
    vertices = [obj.matrix_world @ v.co for v in obj.data.vertices]
    tree = KDTree(len(vertices))
    center_x = (bbox["min"][0] + bbox["max"][0]) / 2
    height = max(bbox["max"][2] - bbox["min"][2], 1e-8)
    for index, point in enumerate(vertices):
        tree.insert(point, index)
    tree.balance()
    mean = sum(tree.find((2*center_x - p.x, p.y, p.z))[2] for p in vertices) / len(vertices)
    return {"bilateral_error_height": round(mean/height, 5), "bilateral_fit": max(0, 1-mean/(height*.1))}


def build() -> None:
    spec = json.loads(Path("/work/finish-spec.json").read_text(encoding="utf-8"))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    import_mesh("/work/" + spec["input"])
    obj = join_meshes()
    before = mesh_stats(obj)
    obj, removed_shells = remove_small_shells(obj)
    clean_geometry(obj)
    ground_and_scale(obj, spec.get("height_m"))
    target = spec.get("target_triangles")
    if target:
        decimate_preserving_silhouette(obj, target)
    single_material(obj)
    projection = None
    if spec.get("project_color"):
        from blender_project_color import project_color

        projection = project_color(obj, "/work/reference.png")
    bpy.context.view_layer.update()
    after = mesh_stats(obj)
    report = {"before": before, "after": after, "removed_small_shells": removed_shells}
    rig_quality = None
    if spec.get("rig"):
        bbox_height = after["bbox"]["max"][2] - after["bbox"]["min"][2]
        bbox_width = max(after["bbox"]["max"][0] - after["bbox"]["min"][0], 1e-6)
        rig = build_rig(obj, bbox_height, bbox_width)
        rig_quality = deformation_test(obj, rig)
        for bone in rig.pose.bones:
            bone.rotation_euler = (0, 0, 0)
        bpy.context.view_layer.update()
    report["rig_quality"] = rig_quality
    if projection is not None:
        if spec.get("rig"):
            report["anatomy"] = bilateral_fit(obj, after["bbox"])
        report["color_projection"] = projection
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    if spec.get("rig"):
        rig.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.wm.save_as_mainfile(filepath="/work/finished.blend", compress=True)
    bpy.ops.export_scene.gltf(filepath="/work/finished.glb", export_format="GLB",
                              use_selection=True, export_animations=False, export_apply=False)
    Path("/work/finish-report.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    build()
