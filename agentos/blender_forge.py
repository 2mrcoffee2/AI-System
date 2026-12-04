"""Интерпретатор ограниченных операций кузницы, только Blender Docker."""

import json
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, "/work")
from blender_asset import camera, render


def build_recipe(recipe, radius=.25):
    bm = bmesh.new()
    try:
        for name, *args in recipe:
            if name in {"box", "oval"}:
                x, y, z, sx, sy, sz = args
                made = (bmesh.ops.create_cube(bm, size=1) if name == "box" else
                        bmesh.ops.create_uvsphere(bm, u_segments=10, v_segments=6, radius=.5))
                matrix = Matrix.Translation((x, y, z)) @ Matrix.Diagonal((sx, sy, sz, 1))
                bmesh.ops.transform(bm, matrix=matrix, verts=made["verts"])
            elif name == "bevel":
                bmesh.ops.bevel(bm, geom=list(bm.edges), offset=args[0], segments=1, affect="EDGES")
            elif name in {"mirror", "array"}:
                original = [*bm.verts, *bm.edges, *bm.faces]
                offsets = [(0, 0, 0)] if name == "mirror" else [
                    tuple(i*x for x in args[1:]) for i in range(1, args[0])]
                for delta in offsets:
                    copied = bmesh.ops.duplicate(bm, geom=original)["geom"]
                    verts = [e for e in copied if isinstance(e, bmesh.types.BMVert)]
                    matrix = (Matrix.Diagonal((-1, 1, 1, 1)) if name == "mirror" else Matrix.Translation(delta))
                    bmesh.ops.transform(bm, matrix=matrix, verts=verts)
            elif name == "subdivide":
                bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=1, use_grid_fill=True)
            elif name == "displace":
                bm.normal_update()
                for vertex in bm.verts:
                    vertex.co += vertex.normal*args[0]
            if len(bm.faces) > 800 or len(bm.verts) > 1000:
                raise ValueError("Превышен бюджет операций")
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        total = sum(len(face.verts)-2 for face in bm.faces)
        coords = [v.co for v in bm.verts]
        if (not 0 < total <= 1400 or not all(edge.is_manifold for edge in bm.edges)
                or not all(face.calc_area() > 1e-9 for face in bm.faces)
                or any(abs(component) > radius for coord in coords for component in coord)):
            raise ValueError("Геометрия не прошла бюджет или границы слота")
        bounds = [[min(v[i] for v in coords), max(v[i] for v in coords)] for i in range(3)]
        mesh = bpy.data.meshes.new("Кузница")
        bm.to_mesh(mesh)
        obj = bpy.data.objects.new("Кандидат", mesh)
        bpy.context.collection.objects.link(obj)
        return obj, {"valid": True, "triangles": total, "bbox": bounds}
    finally:
        bm.free()


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    recipe = json.loads(Path("/work/recipe.json").read_text())
    obj, metrics = build_recipe(recipe["recipe"], recipe["radius"])
    scene = bpy.context.scene
    scene.world = bpy.data.worlds.new("Студия")
    orient = camera(scene, obj)
    orient(Vector((1, -2, .8)))
    render(scene, "front.png")
    Path("/work/geometry.json").write_text(json.dumps(metrics))


if __name__ == "__main__":
    main()
