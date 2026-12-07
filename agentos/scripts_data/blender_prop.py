"""Сборка, UV, три LOD, экспорт и измерения игрового предмета."""

import json
import math
import sys
from pathlib import Path

import bmesh
import bpy

sys.path.insert(0, "/work")

from blender_asset import camera, render
from prop_geometry import Prop, bmesh_fix

FBX = {
    "unity": ("-Z", "Y", 1.0),
    "unreal": ("-Y", "Z", 1.0),
    "godot": ("-Z", "Y", 1.0),
}
WORK = Path("/work")


def select(obj):
    bpy.ops.object.select_all(action="DESELECT")
    obj.hide_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def size(obj):
    return [
        max(v.co[i] for v in obj.data.vertices)
        - min(v.co[i] for v in obj.data.vertices)
        for i in range(3)
    ]


def prepare(spec, vary_palette=False):
    generator = Prop(spec, vary_palette=vary_palette)
    getattr(generator, spec["kind"])()
    copies = list(generator.objects)
    width = max(v.co.x for obj in copies for v in obj.data.vertices) - min(
        v.co.x for obj in copies for v in obj.data.vertices
    )
    for n in range(1, spec["count"]):
        for original in copies:
            clone = original.copy()
            clone.data = original.data.copy()
            bpy.context.collection.objects.link(clone)
            for vertex in clone.data.vertices:
                vertex.co.x += n * width * 1.16
            generator.objects.append(clone)
    select(copies[0])
    for obj in generator.objects:
        obj.select_set(True)
    bpy.ops.object.join()
    obj = bpy.context.object
    obj.name = spec["kind"] + "_LOD0"
    bmesh_fix(obj)
    sizes = size(obj)
    targets = [spec[f"{key}_m"] for key in ("width", "depth", "height")]
    lower = [min(v.co[i] for v in obj.data.vertices) for i in range(3)]
    for vertex in obj.data.vertices:
        for i in range(3):
            vertex.co[i] = (
                (vertex.co[i] - lower[i]) / sizes[i] - (0.5 if i < 2 else 0)
            ) * targets[i]
    obj.data.update()
    select(obj)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(island_margin=0.015)
    bpy.ops.mesh.quads_convert_to_tris()
    bpy.ops.object.mode_set(mode="OBJECT")
    return obj, sorted(generator.parts)


def inspect(obj):
    mesh = obj.data
    mesh.calc_loop_triangles()
    bm = bmesh.new()
    bm.from_mesh(mesh)
    unseen = set(bm.verts)
    shells = 0
    while unseen:
        shells += 1
        queue = [unseen.pop()]
        while queue:
            vertex = queue.pop()
            for e in vertex.link_edges:
                next_vertex = e.other_vert(vertex)
                if next_vertex in unseen:
                    unseen.remove(next_vertex)
                    queue.append(next_vertex)
    closed = all(edge.is_manifold for edge in bm.edges)
    normals = (
        closed
        and all(edge.is_contiguous for edge in bm.edges)
        and bm.calc_volume(signed=True) > 0
    )
    bm.free()
    uv = mesh.uv_layers.active
    return {
        "triangles": len(mesh.loop_triangles),
        "shells": shells,
        "closed": closed,
        "normals": normals,
        "uv": bool(
            uv
            and len(uv.data) == len(mesh.loops)
            and all(math.isfinite(v) for item in uv.data for v in item.uv)
        ),
        "dimensions_m": size(obj),
        "degenerate_triangles": sum(t.area <= 1e-12 for t in mesh.loop_triangles),
    }


def decimate(obj, n, ratio):
    clone = obj.copy()
    clone.data = obj.data.copy()
    clone.name = obj.name.rsplit("_", 1)[0] + f"_LOD{n}"
    bpy.context.collection.objects.link(clone)
    select(clone)
    modifier = clone.modifiers.new("LOD", "DECIMATE")
    modifier.ratio = ratio
    modifier.use_collapse_triangulate = True
    bpy.ops.object.modifier_apply(modifier=modifier.name)
    if n != 1:
        return clone
    # После схлопывания тонкой детали Blender иногда оставляет две наложенные грани.
    # Такие оболочки имеют нулевой объём и теряют одну сторону при экспорте.
    bm = bmesh.new()
    bm.from_mesh(clone.data)
    flat = [v for v in bm.verts if len(v.link_faces) <= 2]
    if flat:
        bmesh.ops.delete(bm, geom=flat, context="VERTS")
        bm.to_mesh(clone.data)
    bm.free()
    return clone


def export(obj, name, preset, extras=()):
    select(obj)
    for extra in extras:
        extra.hide_set(False)
        extra.select_set(True)
    forward, up, scale = FBX[preset]
    bpy.ops.export_scene.gltf(
        filepath=str(WORK / (name + ".glb")),
        export_format="GLB",
        use_selection=True,
        export_animations=False,
        export_yup=True,
    )
    bpy.ops.export_scene.fbx(
        filepath=str(WORK / (name + ".fbx")),
        use_selection=True,
        object_types={"MESH"},
        axis_forward=forward,
        axis_up=up,
        global_scale=scale,
        apply_unit_scale=True,
        apply_scale_options="FBX_SCALE_UNITS",
        bake_anim=False,
        path_mode="COPY", embed_textures=True,
    )


def build():
    data = json.loads((WORK / "spec.json").read_text())
    spec = data["spec"]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.world = bpy.data.worlds.new("Фон")
    scene.unit_settings.system = "METRIC"
    obj, parts = prepare(spec, data.get("vary_palette", False))
    lods = [obj, decimate(obj, 1, 0.5), decimate(obj, 2, 0.25)]
    from blender_kit_style import palette

    for model in lods:
        palette(model.data)
        model.data.materials[0] = obj.data.materials[0]
    rows = []
    for model, filename, ratio in zip(
        lods, ("model", "lod1", "lod2"), (1, 0.5, 0.25), strict=True
    ):
        rows.append(inspect(model) | {"target_ratio": ratio})
        export(model, filename, spec["preset"])
        if model != obj:
            model.hide_render = True
            model.hide_set(True)
    select(obj)
    orient = camera(scene, obj)
    scene.display.shading.color_type = "TEXTURE"
    scene.world.color = (0.78, 0.78, 0.78)
    for filename, direction in (
        ("preview.png", (1.15, -2.45, 0.94)),
        ("front.png", (0, -1, 0)),
        ("side.png", (1, 0, 0)),
        ("back.png", (0, 1, 0)),
    ):
        orient(direction)
        render(scene, filename)
    orient((1.15, -2.45, 0.94))
    for filename, fraction in (("detail-upper.png", .72), ("detail-lower.png", .27)):
        orient((.7, -2., .3))
        scene.camera.location.z += (fraction-.5)*spec["height_m"]
        scene.camera.data.ortho_scale = max(size(obj))*.65
        render(scene, filename)
    orient((1.15, -2.45, .94))
    scene.camera.data.ortho_scale = obj.dimensions.length*1.06
    bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, spec["height_m"]/2))
    collider = bpy.context.object
    collider.name = "UCX_" + spec["kind"]
    collider.dimensions = size(obj)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    export(obj, "game", spec["preset"], (lods[1], collider))
    collider.hide_render = True
    collider.hide_set(True)
    lods[1].hide_set(True)
    bpy.ops.wm.save_as_mainfile(filepath=str(WORK / "model.blend"), compress=True)
    base = rows[0]
    before = set(scene.objects)
    bpy.ops.import_scene.gltf(filepath=str(WORK / "model.glb"))
    imported = [o for o in scene.objects if o not in before and o.type == "MESH"]
    roundtrip = sum(inspect(o)["triangles"] for o in imported)
    checks = {
        "triangles": 0 < base["triangles"] <= 150000,
        "closed_shells": base["closed"],
        "normals": base["normals"],
        "uv": all(row["uv"] for row in rows),
        "nondegenerate": base["degenerate_triangles"] == 0,
        "dimensions": all(
            abs(value - spec[f"{axis}_m"]) < 1e-4
            for value, axis in zip(
                base["dimensions_m"], ("width", "depth", "height"), strict=True
            )
        ),
        "lod": all(
            0 < row["triangles"] < base["triangles"]
            and abs(row["triangles"] / base["triangles"] - row["target_ratio"]) <= 0.085
            for row in rows[1:]
        ),
        "materials": 1 <= len(obj.data.materials) <= 4,
        "roundtrip": roundtrip == base["triangles"],
    }
    forward, up, scale = FBX[spec["preset"]]
    result = (
        data
        | base
        | {
            "parts": parts,
            "lods": rows,
            "materials": [mat.name for mat in obj.data.materials],
            "export": {
                "units": "m",
                "glb_up": "Y",
                "fbx_forward": forward,
                "fbx_up": up,
                "fbx_scale": scale,
                "preset": spec["preset"],
                "origin": "ground_center",
            },
            "roundtrip": {"triangles": roundtrip, "animated": False},
            "validity": {
                "status": "passed" if all(checks.values()) else "failed",
                "checks": checks,
            },
        }
    )
    from blender_prop_import import audit

    result["game_import"] = audit()
    checks["game_import"] = all(row["passed"] for row in result["game_import"].values())
    result["validity"]["status"] = "passed" if all(checks.values()) else "failed"
    (WORK / "scene-report.json").write_text(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    build()
