"""Измерить игровые LOD и коллайдер после повторного импорта обоих форматов."""

import json
from collections import Counter
from pathlib import Path

import bpy


def measure(obj):
    mesh = obj.data
    mesh.calc_loop_triangles()
    # Совпадающие позиции на швах объединяются точно, без допуска по расстоянию.
    edges = Counter()
    for face in mesh.polygons:
        ring = [tuple(mesh.vertices[i].co) for i in face.vertices]
        edges.update(tuple(sorted((a, b))) for a, b in zip(ring, ring[1:] + ring[:1], strict=True))
    closed = bool(edges) and all(count == 2 and a != b for (a, b), count in edges.items())
    uv = mesh.uv_layers.active
    points = [obj.matrix_world @ v.co for v in mesh.vertices]
    return {"closed": closed, "triangles": len(mesh.loop_triangles),
            "dimensions": [max(v[i] for v in points)-min(v[i] for v in points) for i in range(3)],
            "uv": bool(uv and all(0 <= x <= 1 for item in uv.data for x in item.uv))}


def audit():
    spec = json.loads(Path("/work/spec.json").read_text())["spec"]
    kind = spec["kind"]
    target = [spec[key+"_m"] for key in ("width", "depth", "height")]
    rows = {}
    for fmt in ("glb", "fbx"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        importer = bpy.ops.import_scene.gltf if fmt == "glb" else bpy.ops.import_scene.fbx
        importer(filepath="/work/game."+fmt)
        parts = {o.name: measure(o) for o in bpy.context.scene.objects if o.type == "MESH"}
        fine, coarse, box = [parts[name] for name in (kind+"_LOD0", kind+"_LOD1", "UCX_"+kind)]
        checks = {"closed": all(m["closed"] for m in parts.values()), "uv": fine["uv"] and coarse["uv"],
                  "budget": 0 < coarse["triangles"] < fine["triangles"] <= 150000 and box["triangles"] == 12,
                  "scale": all(abs(a-b) < .001 for m in (fine, box)
                               for a, b in zip(m["dimensions"], target, strict=True))}
        rows[fmt] = {"meshes": parts, "checks": checks, "passed": all(checks.values())}
    return rows


if __name__ == "__main__":
    rows = audit()
    Path("/work/imports.json").write_text(json.dumps(rows, indent=2))
