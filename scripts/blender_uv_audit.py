"""Измерение растяжения и перекрытий треугольных островов после импорта."""

import json
import math
from collections import defaultdict
from pathlib import Path

import bpy
from mathutils.geometry import intersect_tri_tri_2d


def audit():
    bins = defaultdict(list)
    maximum = 1.
    overlaps = collapsed = 0
    for obj in bpy.context.scene.objects:
        if obj.type != "MESH" or not obj.vertex_groups:
            continue
        mesh = obj.data
        mesh.calc_loop_triangles()
        uv = mesh.uv_layers.active.data
        for face in mesh.loop_triangles:
            p, q, r = [mesh.vertices[i].co for i in face.vertices]
            a, b, c = [uv[i].uv.copy() for i in face.loops]
            lengths = [((i-j).length, (u-v).length) for i, j, u, v in
                       ((p, q, a, b), (p, r, a, c), (q, r, b, c))]
            if min(w for w, _ in lengths) <= 1e-10 or face.area <= 1e-12:
                collapsed += 1
                continue
            ratios = [s/w for w, s in lengths]
            maximum = max(maximum, max(ratios)/max(min(ratios), 1e-12))
            tri = (a, b, c)
            cells = [(x, y) for x in range(math.floor(min(v.x for v in tri)*128),
                                            math.floor(max(v.x for v in tri)*128)+1)
                     for y in range(math.floor(min(v.y for v in tri)*128),
                                    math.floor(max(v.y for v in tri)*128)+1)]
            seen = set()
            for cell in cells:
                for other in bins[cell]:
                    if id(other) not in seen:
                        overlaps += int(intersect_tri_tri_2d(*tri, *other))
                        seen.add(id(other))
                bins[cell].append(tri)
    return {"max_edge_scale_ratio": maximum, "limit": 1.02, "overlapping_pairs": overlaps,
            "degenerate_source_faces": collapsed, "passed": bool(bins) and maximum <= 1.02 and not overlaps}


results = {}
for suffix in ("glb", "fbx"):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    importer = bpy.ops.import_scene.gltf if suffix == "glb" else bpy.ops.import_scene.fbx
    importer(filepath="/work/model." + suffix)
    results[suffix] = audit()
Path("/work/uv-audit.json").write_text(json.dumps(results, indent=2))
