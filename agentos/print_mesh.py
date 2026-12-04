"""Анализ печати и экспорт 3MF. Выполняется в контейнере 3D."""

import json
import math
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import trimesh
from mesh_report import MAX_FACES, report_mesh
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

THREEMF = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
</Types>"""
RELATIONSHIPS = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>"""


def export_3mf(mesh, path):
    model = ET.Element(
        "model", {"xmlns": THREEMF, "unit": "millimeter", "xml:lang": "ru"}
    )
    resources = ET.SubElement(model, "resources")
    obj = ET.SubElement(resources, "object", {"id": "1", "type": "model"})
    geometry = ET.SubElement(obj, "mesh")
    verts = ET.SubElement(geometry, "vertices")
    for x, y, z in mesh.vertices:
        ET.SubElement(
            verts, "vertex", {"x": f"{x:.9g}", "y": f"{y:.9g}", "z": f"{z:.9g}"}
        )
    tris = ET.SubElement(geometry, "triangles")
    for a, b, c in mesh.faces:
        ET.SubElement(tris, "triangle", {"v1": str(a), "v2": str(b), "v3": str(c)})
    build = ET.SubElement(model, "build")
    ET.SubElement(build, "item", {"objectid": "1"})
    with ZipFile(path, "x", compression=ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES)
        archive.writestr("_rels/.rels", RELATIONSHIPS)
        archive.writestr(
            "3D/3dmodel.model",
            ET.tostring(model, encoding="utf-8", xml_declaration=True),
        )


def orientation(mesh, axis, sign, printer, angle):
    local = [i for i in range(3) if i != axis]
    size = [float(mesh.extents[i]) for i in [*local, axis]]
    fits = all(
        value <= limit + 0.001 for value, limit in zip(size, printer, strict=True)
    )
    rotated_xy = False
    if not fits:
        swapped = [size[1], size[0], size[2]]
        if all(
            value <= limit + 0.001
            for value, limit in zip(swapped, printer, strict=True)
        ):
            size, fits, rotated_xy = swapped, True, True
    coords = mesh.triangles[:, :, axis] * sign
    normal = mesh.face_normals[:, axis] * sign
    # Контакт с опорной плоскостью считаем по граням, целиком лежащим на ней.
    base = (coords.max(axis=1) <= coords.min() + 0.02) & (normal < -0.99)
    base_mm2 = float(mesh.area_faces[base].sum())
    overhang = (normal < -math.sin(math.radians(angle))) & ~base
    overhang_mm2 = float(mesh.area_faces[overhang].sum())
    area = float(mesh.area)
    return {
        "up": ("+" if sign > 0 else "-") + "XYZ"[axis],
        "rotate_xy": rotated_xy,
        "dimensions_mm": [round(value, 5) for value in size],
        "fits_volume": fits,
        "flat_base": base_mm2 >= max(0.03, 0.03 * size[0] * size[1]),
        "base_mm2": round(base_mm2, 3),
        "overhang_mm2": round(overhang_mm2, 3),
        "overhang_fraction": round(overhang_mm2 / area, 6) if area > 0 else 1.0,
    }


def minimum_detail(mesh, geometry):
    """Верхняя оценка минимальной детали по замерам, отверстиям и тонким оболочкам."""
    found = {}
    if wall := geometry.get("wall"):
        found["sampled_wall"] = wall["min_mm"]
    if holes := geometry.get("holes"):
        found["hole"] = min(item["diameter_mm"] for item in holes)
    if geometry.get("shells", 0) > 1 and len(mesh.faces) <= MAX_FACES:
        edges = mesh.edges
        graph = coo_matrix(
            (np.ones(len(edges)), (edges[:, 0], edges[:, 1])),
            shape=(len(mesh.vertices),) * 2,
        )
        count, labels = connected_components(graph, directed=False)
        bounds_min = np.full((count, 3), np.inf)
        bounds_max = np.full((count, 3), -np.inf)
        np.minimum.at(bounds_min, labels, mesh.vertices)
        np.maximum.at(bounds_max, labels, mesh.vertices)
        found["shell"] = float(np.min(bounds_max - bounds_min))
    return {
        "estimated_mm": round(min(found.values()), 4) if found else None,
        "samples": found,
    }


def analyze(path, settings, output=None):
    mesh = trimesh.load(path, force="mesh")
    if not len(mesh.faces) or not np.isfinite(mesh.vertices).all():
        raise ValueError("STL пуст или содержит неконечные координаты.")
    min_wall = max(settings["min_wall_mm"], settings.get("nozzle_mm", 0))
    geom = report_mesh(mesh, min_wall)
    printer = settings["volume_mm"]
    angle = settings["overhang_angle_deg"]
    orientations = [
        orientation(mesh, axis, sign, printer, angle)
        for axis, sign in [(2, 1), (2, -1), (0, 1), (0, -1), (1, 1), (1, -1)]
    ]
    current = orientations[0]
    best = min(
        orientations,
        key=lambda row: (
            not row["fits_volume"],
            not row["flat_base"],
            row["overhang_fraction"],
            -row["base_mm2"],
        ),
    )
    detail = minimum_detail(mesh, geom)
    wall = geom["wall"]
    min_detail = max(settings["min_detail_mm"], settings.get("nozzle_mm", 0), settings.get("layer_mm", 0))
    checks = {
        "watertight": geom["watertight"],
        "outward_normals": geom["normals"] == "outward",
        "volume": best["fits_volume"],
        "flat_base": best["flat_base"],
        "wall": wall["thin_status"] == "ok" if wall and wall["thin_status"] != "unavailable" else None,
        "detail": (
            detail["estimated_mm"] >= min_detail
            if detail["estimated_mm"] is not None
            else None
        ),
        "supports_free_estimate": best["overhang_fraction"] <= 0.02,
    }
    result = geom | {
        "print": {
            "units": "mm",
            "check_type": "sampled_estimates",
            "settings": settings,
            "input_orientation": current,
            "recommended_orientation": best,
            "candidates": orientations,
            "minimum_detail": detail,
            "checks": checks,
            "status": "passed"
            if all(value is True for value in checks.values())
            else "review",
        },
        "3mf": None,
    }
    if (
        output
        and geom["watertight"]
        and geom["normals"] == "outward"
        and len(mesh.faces) <= MAX_FACES
    ):
        export_3mf(mesh, output)
        result["3mf"] = Path(output).name
    return result


if __name__ == "__main__":
    path, settings_path, *output = sys.argv[1:]
    settings = json.loads(Path(settings_path).read_text())
    print(
        json.dumps(
            analyze(path, settings, output[0] if output else None),
            ensure_ascii=False,
            allow_nan=False,
        )
    )
