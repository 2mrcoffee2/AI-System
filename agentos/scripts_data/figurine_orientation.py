"""Оценка поворотов печатной фигурки и карты свесов, выполняется внутри Docker."""

import json
from pathlib import Path

import numpy as np
import trimesh
from mesh_report import wall_thickness
from print_mesh import orientation
from scipy.spatial import cKDTree

root = Path("/work")


def choose(mesh, settings):
    options = []
    rotations = {}
    for axis in ("x", "y"):
        for angle in (0, 10, -10, 25, -25, 45, -45, 90, -90, 180):
            if axis == "y" and angle in (0, 180):
                continue
            transform = trimesh.transformations.rotation_matrix(np.deg2rad(angle),
                                                                (1, 0, 0) if axis == "x" else (0, 1, 0))
            trial = mesh.copy()
            trial.apply_transform(transform)
            row = orientation(trial, 2, 1, settings["volume_mm"], settings["overhang_angle_deg"])
            row.update(axis=axis, angle_deg=angle)
            options.append(row)
            rotations[axis, angle] = transform
    best = min(options, key=lambda r: (not r["fits_volume"], not r["flat_base"], r["overhang_mm2"], -r["base_mm2"]))
    transform = rotations[best["axis"], best["angle_deg"]]
    mesh.apply_transform(transform)
    if best["rotate_xy"]:
        yaw = trimesh.transformations.rotation_matrix(np.pi / 2, (0, 0, 1))
        mesh.apply_transform(yaw)
        transform = yaw @ transform
    offset = -mesh.bounds[0, 2]
    mesh.apply_translation([0, 0, offset])
    transform[2, 3] += offset
    return best, options, transform


def regions(mesh, labels, transform, settings):
    points = trimesh.transform_points([point for point, _ in labels], transform)
    tree = cKDTree(points)
    names = np.asarray([name for _, name in labels])
    heights = mesh.triangles[:, :, 2].max(axis=1)
    areas = mesh.area_faces
    categories = names[tree.query(mesh.triangles_center)[1]]
    categories = np.where(heights <= settings["base_mm"], "основание", categories)
    angles = np.degrees(np.arcsin(np.clip(-mesh.face_normals[:, 2], -1, 1)))
    unsupported = (angles > settings["overhang_angle_deg"]) & (heights > .02)
    # Две опоры по сторонам почти горизонтальной нижней грани дают кандидат на мост.
    # Проверка относится к сечению на один слой ниже, длина пролёта приводится в мм.
    layer = settings.get("layer_mm", .2)
    bridges = {}
    levels = np.floor(mesh.triangles_center[:, 2] / layer).astype(int)
    horizontal = np.flatnonzero(unsupported & (angles > 80))
    bottom = mesh.triangles[:, :, 2].min(axis=1)
    for level in np.unique(levels[horizontal]):
        z = (level - .5) * layer
        tri = mesh.triangles[(bottom <= z) & (heights > z)]
        if not len(tri):
            continue
        starts = tri
        ends = np.roll(tri, -1, axis=1)
        cut = (starts[:, :, 2] > z) != (ends[:, :, 2] > z)
        a, b = starts[cut], ends[cut]
        lines = (a + (b-a) * ((z-a[:, 2]) / (b[:, 2]-a[:, 2]))[:, None]).reshape(-1, 2, 3)
        candidates = horizontal[levels[horizontal] == level]
        for idx in candidates[::max(1, len(candidates) // 32)]:
            point = mesh.triangles_center[idx]
            for axis in (0, 1):
                a, b = lines[:, 0], lines[:, 1]
                keep = (a[:, 1-axis] > point[1-axis]) != (b[:, 1-axis] > point[1-axis])
                a, b = a[keep], b[keep]
                t = (point[1-axis] - a[:, 1-axis]) / (b[:, 1-axis] - a[:, 1-axis])
                crossings = a[:, axis] + t * (b[:, axis] - a[:, axis])
                low, high = crossings[crossings < point[axis]], crossings[crossings >= point[axis]]
                if len(low) and len(high) and len(low) % 2 == 0:
                    span = round(float(min(high) - max(low)), 2)
                    name = categories[idx]
                    if name not in bridges or span > bridges[name]["sample_span_mm"]:
                        bridges[name] = {"sample_span_mm": span, "at_mm": point.round(3).tolist()}
    rows = {}
    for name in np.unique(categories):
        selected = categories == name
        problem = selected & unsupported
        indices = np.flatnonzero(problem)
        rows[name] = {"bridge_candidate": bridges.get(name), "surface_mm2": round(float(areas[selected].sum()), 3),
                      "overhang_mm2": round(float(areas[problem].sum()), 3),
                      "overhang_angle_max_deg": round(float(angles[selected].max()), 2),
                      "example_mm": mesh.triangles_center[indices[areas[indices].argmax()]].round(3).tolist()
                      if len(indices) else None}
    def summarize(samples, valid, thin):
        groups = np.where(samples[:, 2] < settings["base_mm"], "основание", names[tree.query(samples)[1]])
        for name in np.unique(groups):
            keep = (groups == name) & valid
            count = int(keep.sum())
            problems = samples[keep & thin]
            rows.setdefault(name, {}).update(wall_samples=count,
                thin_percent=round(100 * len(problems) / count, 3) if count else None,
                thin_examples_mm=problems[:3].round(3).tolist())

    wall_thickness(mesh, 1, settings["min_wall_mm"], summarize)
    return rows


if __name__ == "__main__":
    settings = json.loads((root / "orientation-settings.json").read_text())
    mesh = trimesh.load(root / settings["mesh"], force="mesh")
    best, options, transform = choose(mesh, settings)
    source = json.loads((root / "part-locations.json").read_text())
    (root / "orientation.json").write_text(json.dumps({
        "selected": best, "candidates": options, "transform": transform.tolist(),
        "regions": regions(mesh, source, transform, settings)}, ensure_ascii=False))
    mesh.export(root / "oriented.stl")
