"""Слияние модульного персонажа, подставка и плоский срез в Blender."""

import json
from pathlib import Path

import bmesh
import bpy

WORK = Path("/work")


def select_active(objects):
    bpy.ops.object.select_all(action="DESELECT")
    for obj in objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = objects[0]


def components(mesh):
    unseen = set(mesh.verts)
    regions = []
    while unseen:
        seed = unseen.pop()
        region, queue = [seed], [seed]
        while queue:
            vertex = queue.pop()
            for edge in vertex.link_edges:
                adjacent = edge.other_vert(vertex)
                if adjacent in unseen:
                    unseen.remove(adjacent)
                    queue.append(adjacent)
                    region.append(adjacent)
        regions.append(region)
    return sorted(regions, key=len, reverse=True)


def acquire_mesh():
    bpy.ops.import_scene.gltf(filepath=str(WORK / "input.glb"))
    bpy.context.scene.frame_set(1)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    objects = []
    for original in list(bpy.context.scene.objects):
        if original.type != "MESH":
            continue
        evaluated = original.evaluated_get(depsgraph)
        geometry = bpy.data.meshes.new_from_object(evaluated, depsgraph=depsgraph)
        geometry.transform(evaluated.matrix_world)
        obj = bpy.data.objects.new("Печатный компонент", geometry)
        bpy.context.collection.objects.link(obj)
        # Оставляем индексы исходных групп занятыми до добавления меток частей.
        for group in original.vertex_groups:
            obj.vertex_groups.new(name=group.name)
        labels = {}
        for v in geometry.vertices:
            name = original.name
            if v.groups:
                group = max(v.groups, key=lambda g: g.weight).group
                bone = original.vertex_groups[group].name if group < len(original.vertex_groups) else ""
                if name.startswith("staff"):
                    name = "посох"
                elif bone.startswith(("Hand.", "Thumb.", "Index.", "Middle.", "Ring.", "Little.")):
                    name = "кисть и пальцы"
                elif bone == "Head" and original.name.startswith("Лицо"):
                    name = "лицо и нос"
                elif name.startswith("cloak"):
                    name = "плащ и листья"
            if name not in labels:
                labels[name] = obj.vertex_groups.new(name="region_" + name)
            labels[name].add([v.index], 1, "REPLACE")
        objects.append(obj)
    if not objects:
        raise ValueError("GLB не содержит модели")
    select_active(objects)
    if len(objects) > 1:
        bpy.ops.object.join()
    result = bpy.context.object
    if not result.data.vertices:
        raise ValueError("Сетка GLB пуста")
    return result


def pedestal(obj, settings, voxel):
    vertices = obj.data.vertices
    h, base = settings["height_mm"], settings["base_mm"]
    z_min, z_max = min(v.co.z for v in vertices), max(v.co.z for v in vertices)
    body_height = h - base
    if z_max - z_min <= 1e-6:
        raise ValueError("Высота входной модели слишком мала")
    scale = body_height / (z_max - z_min)
    lower = [v.co for v in vertices if v.co.z <= z_min + (z_max - z_min) * 0.055]
    x0 = (min(v.x for v in lower) + max(v.x for v in lower)) * 0.5
    y0 = (min(v.y for v in lower) + max(v.y for v in lower)) * 0.5
    overlap = min(base * 0.4, max(0.5, voxel * 2.5))
    for vertex in vertices:
        x, y, z = vertex.co
        vertex.co = (
            (x - x0) * scale,
            (y - y0) * scale,
            (z - z_min) * scale + base - overlap,
        )
    locations = []
    for v in vertices:
        names = [obj.vertex_groups[g.group].name[7:] for g in v.groups
                 if g.group < len(obj.vertex_groups) and obj.vertex_groups[g.group].name.startswith("region_")]
        locations.append([list(v.co), names[-1] if names else "тело"])
    (WORK / "part-locations.json").write_text(json.dumps(locations, ensure_ascii=False))
    radius = max(
        (v.co.xy.length for v in vertices if v.co.z <= base + body_height * 0.055),
        default=0,
    )
    radius += max(2, body_height * 0.023)
    if radius * 2 > 4 * h or max(v.co.length for v in vertices) > 5 * h:
        raise ValueError("Пропорции GLB превышают безопасный размер воксельной сетки")
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=64, radius=radius, depth=base, location=(0, 0, base * 0.5)
    )
    support = bpy.context.object
    select_active([support])
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    select_active([obj, support])
    bpy.ops.object.join()
    return radius


def unify(obj, voxel, target):
    select_active([obj])
    obj.data.remesh_voxel_size = voxel
    obj.data.use_remesh_preserve_volume = True
    bpy.ops.object.voxel_remesh()
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    if not bm.verts:
        raise ValueError("Ремеш не создал поверхность")
    regions = components(bm)
    detached_vertices = sum(len(group) for group in regions[1:])
    if detached_vertices > len(bm.verts) * 0.15:
        raise ValueError("Слишком много геометрии отделено от основания")
    bmesh.ops.delete(
        bm, geom=[v for region in regions[1:] for v in region], context="VERTS"
    )
    cut = max(voxel * 0.50, min(v.co.z for v in bm.verts) + voxel)
    bmesh.ops.bisect_plane(
        bm,
        geom=list(bm.verts) + list(bm.edges) + list(bm.faces),
        dist=1e-5,
        plane_co=(0, 0, cut),
        plane_no=(0, 0, 1),
        clear_inner=True,
    )
    cap = [
        e
        for e in bm.edges
        if e.is_boundary and all(abs(v.co.z - cut) < 1e-4 for v in e.verts)
    ]
    bmesh.ops.holes_fill(bm, edges=cap, sides=0)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    z0 = min(v.co.z for v in bm.verts)
    z1 = max(v.co.z for v in bm.verts)
    factor = target / (z1 - z0)
    locations = json.loads((WORK / "part-locations.json").read_text())
    for point, _ in locations:
        point[2] -= z0
        point[:] = [value * factor for value in point]
    (WORK / "part-locations.json").write_text(json.dumps(locations, ensure_ascii=False))
    for v in bm.verts:
        v.co.z -= z0
        v.co *= factor
    closed = all(e.is_manifold and e.is_contiguous for e in bm.edges)
    bm.to_mesh(obj.data)
    bm.free()
    if not closed:
        raise ValueError("Плоский срез не замкнулся")
    obj.data.calc_loop_triangles()
    if len(obj.data.loop_triangles) > 48_000:
        decimate = obj.modifiers.new("Бюджет печатной сетки", "DECIMATE")
        decimate.ratio = 48_000 / len(obj.data.loop_triangles)
        bpy.ops.object.modifier_apply(modifier=decimate.name)
    return {
        "removed_islands": len(regions) - 1,
        "removed_vertices": detached_vertices,
        "base_cut_mm": round(cut, 4),
    }


def main():
    settings = json.loads((WORK / "figurine-settings.json").read_text())
    bpy.ops.wm.read_factory_settings(use_empty=True)
    obj = acquire_mesh()
    voxel = max(0.13, settings["height_mm"] / 235)
    radius = pedestal(obj, settings, voxel)
    metrics = unify(obj, voxel, settings["height_mm"])
    select_active([obj])
    bpy.ops.wm.stl_export(
        filepath=str(WORK / "solid.stl"), export_selected_objects=True
    )
    metrics |= {
        "voxel_mm": voxel,
        "pedestal_radius_mm": radius,
        "target_height_mm": settings["height_mm"],
    }
    (WORK / "solid-metrics.json").write_text(json.dumps(metrics, ensure_ascii=False))


if __name__ == "__main__":
    main()
