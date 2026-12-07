"""T19.11: отчёт о геометрии STL. Выполняется ТОЛЬКО в контейнере agentos-sandbox:3d.

Хост этот модуль не импортирует: SceneTools читает его текст и передаёт в `python -c`.
Нужны trimesh, numpy и scipy (они есть в образе); shapely, rtree и embree не нужны —
сечения, дыры и толщина стенок считаются здесь на numpy.

Вывод — одна строка JSON:
  bbox, extents, faces, watertight, volume_mm3, shells (связных оболочек), genus,
  normals (outward | inward | inconsistent | unknown), winding_consistent,
  holes [{axis, center, diameter_mm, circularity, kind: through | blind}], cavities [...],
  wall {min_mm, p05_mm, median_mm, samples} | null,
  checks {имя: {status: ok | fail | unavailable, detail}}.
"""

import json
import sys

import numpy as np
import trimesh
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

MAX_FACES = 200_000
WALL_SAMPLES = 256
# Середина — где ищем дыры; края — чтобы отличить сквозную (оба края), глухую (один)
# и внутреннюю полость (ни одного). Глухие дыры мельче половины детали не находятся.
SLICES = (0.02, 0.5, 0.98)


def check(status, detail=""):
    return {"status": status, "detail": detail}


def edges_info(faces):
    directed = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    undirected = np.sort(directed, axis=1)
    unique_edges, counts = np.unique(undirected, axis=0, return_counts=True)
    # Согласованная ориентация: каждое направленное ребро встречается ровно один раз.
    _, directed_counts = np.unique(directed, axis=0, return_counts=True)
    return len(unique_edges), bool(np.all(counts == 2)), bool(np.all(directed_counts == 1))


def shells_count(mesh):
    faces = mesh.faces
    rows = np.concatenate([faces[:, 0], faces[:, 1], faces[:, 2]])
    cols = np.concatenate([faces[:, 1], faces[:, 2], faces[:, 0]])
    graph = coo_matrix((np.ones(len(rows)), (rows, cols)), shape=(len(mesh.vertices),) * 2)
    _, labels = connected_components(graph, directed=False)
    used = np.unique(labels[np.unique(faces)])
    return len(used)


def section_loops(mesh, axis, value):
    """Замкнутые контуры сечения плоскостью coord[axis] = value в 2D (две другие оси).

    Точка пересечения задаётся ребром сетки (парой вершин), а не координатами: у соседних
    граней общее ребро даёт одну и ту же точку, поэтому контуры собираются без округлений.
    """
    other = [index for index in range(3) if index != axis]
    vertices = np.asarray(mesh.vertices)
    distance = vertices[:, axis] - value
    distance[np.abs(distance) < 1e-9] = 1e-9  # вершина на плоскости — сдвиг, чтобы не было вырожденных отрезков
    faces = np.asarray(mesh.faces)
    signs = np.sign(distance[faces])
    crossing = faces[~(np.all(signs > 0, axis=1) | np.all(signs < 0, axis=1))]
    points, links = {}, {}
    for face in crossing:
        edges = []
        for first, second in ((face[0], face[1]), (face[1], face[2]), (face[2], face[0])):
            if distance[first] * distance[second] < 0:
                low_vertex, high_vertex = (first, second) if first < second else (second, first)
                edge = (int(low_vertex), int(high_vertex))
                if edge not in points:
                    ratio = distance[low_vertex] / (distance[low_vertex] - distance[high_vertex])
                    point = vertices[low_vertex] + ratio * (vertices[high_vertex] - vertices[low_vertex])
                    points[edge] = point[other]
                edges.append(edge)
        if len(edges) == 2:
            links.setdefault(edges[0], []).append(edges[1])
            links.setdefault(edges[1], []).append(edges[0])
    used, loops = set(), []
    for start in links:
        if start in used:
            continue
        loop, previous, current = [start], None, start
        used.add(start)
        while True:
            following = [item for item in links[current] if item != previous]
            if not following:
                break
            previous, current = current, following[0]
            if current == start:
                break
            if current in used:
                break
            used.add(current)
            loop.append(current)
        if current == start and len(loop) >= 3:
            loops.append(np.array([points[edge] for edge in loop]))
    return loops


def polygon_area(points):
    x, y = points[:, 0], points[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def inside(point, polygon):
    x, y = point
    xs, ys = polygon[:, 0], polygon[:, 1]
    xn, yn = np.roll(xs, -1), np.roll(ys, -1)
    crosses = ((ys > y) != (yn > y)) & (x < (xn - xs) * (y - ys) / (yn - ys + 1e-30) + xs)
    return bool(np.count_nonzero(crosses) % 2)


def holes_in_section(mesh, axis, value):
    """Внутренние контуры (дыры) сечения: контур нечётной глубины вложенности."""
    loops = section_loops(mesh, axis, value)
    found = []
    for index, loop in enumerate(loops):
        depth = sum(inside(loop[0], other) for number, other in enumerate(loops) if number != index)
        if depth % 2 == 1:
            area = abs(polygon_area(loop))
            perimeter = float(np.sum(np.linalg.norm(np.roll(loop, -1, axis=0) - loop, axis=1)))
            if area <= 1e-6 or perimeter <= 0:
                continue
            found.append({"center2d": loop.mean(axis=0), "diameter_mm": 2 * float(np.sqrt(area / np.pi)),
                          "circularity": 4 * np.pi * area / perimeter ** 2})
    return found


def find_holes(mesh):
    """Дыры по сечениям вдоль X, Y, Z: kind — through (сквозная), blind (глухая) или cavity (полость)."""
    holes = []
    low, high = mesh.bounds
    for axis in range(3):
        span = high[axis] - low[axis]
        if span <= 0:
            continue
        per_slice = [holes_in_section(mesh, axis, low[axis] + span * part) for part in SLICES]
        middle = per_slice[1]
        for hole in middle:
            def same(other, hole=hole):
                return (np.linalg.norm(other["center2d"] - hole["center2d"]) < max(0.5, hole["diameter_mm"] * 0.2)
                        and abs(other["diameter_mm"] - hole["diameter_mm"]) < max(0.3, hole["diameter_mm"] * 0.1))
            ends = sum(any(same(other) for other in group) for group in (per_slice[0], per_slice[2]))
            kind = "through" if ends == 2 else "blind" if ends == 1 else "cavity"
            center = [None, None, None]
            other_axes = [index for index in range(3) if index != axis]
            center[axis] = round(float(low[axis] + span / 2), 3)
            for position, index in enumerate(other_axes):
                center[index] = round(float(hole["center2d"][position]), 3)
            holes.append({"axis": "XYZ"[axis], "center": center, "diameter_mm": round(hole["diameter_mm"], 2),
                          "circularity": round(float(hole["circularity"]), 3), "kind": kind})
    return holes


def ray_distances(origins, directions, triangles):
    """Расстояние до ближайшего пересечения луча с треугольниками (Möller–Trumbore), inf — нет."""
    v0, v1, v2 = triangles[:, 0], triangles[:, 1], triangles[:, 2]
    edge1, edge2 = v1 - v0, v2 - v0
    result = np.full(len(origins), np.inf)
    for index, (origin, direction) in enumerate(zip(origins, directions, strict=True)):
        p = np.cross(direction, edge2)
        det = np.einsum("ij,ij->i", edge1, p)
        valid = np.abs(det) > 1e-12
        inv = np.zeros_like(det)
        inv[valid] = 1.0 / det[valid]
        t_vec = origin - v0
        u = np.einsum("ij,ij->i", t_vec, p) * inv
        q = np.cross(t_vec, edge1)
        v = np.einsum("j,ij->i", direction, q) * inv
        t = np.einsum("ij,ij->i", edge2, q) * inv
        hit = valid & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-6)
        if np.any(hit):
            result[index] = float(np.min(t[hit]))
    return result


def wall_thickness(mesh, normals_sign, min_wall=None, region_samples=None):
    if len(mesh.faces) == 0:
        return None
    rng = np.random.default_rng(0)  # одинаковый отчёт на одной сетке
    areas = mesh.area_faces
    chosen = rng.choice(len(mesh.faces), size=max(WALL_SAMPLES, 1024) if min_wall is not None else min(WALL_SAMPLES, len(mesh.faces) * 4), p=areas / areas.sum())
    weights = rng.random((len(chosen), 2))
    flip = weights.sum(axis=1) > 1
    weights[flip] = 1 - weights[flip]
    tri = mesh.triangles[chosen]
    points = tri[:, 0] + weights[:, :1] * (tri[:, 1] - tri[:, 0]) + weights[:, 1:] * (tri[:, 2] - tri[:, 0])
    inward = -mesh.face_normals[chosen] * normals_sign
    distances = ray_distances(points + inward * 1e-4, inward, mesh.triangles)
    valid = np.isfinite(distances)
    thin = valid & (distances < (min_wall or 0))
    if region_samples:
        region_samples(points, valid, thin)
    measured = distances[valid]
    if not len(measured):
        return None
    result = {"min_mm": round(float(np.min(measured)), 3), "p05_mm": round(float(np.percentile(measured, 5)), 3),
            "median_mm": round(float(np.median(measured)), 3), "samples": len(measured)}
    if min_wall is not None:
        fraction = float(thin.mean() * 100)
        coverage = float(valid.mean())
        status = ("not_ready" if fraction > 3 else "unavailable" if coverage < .97
                  else "warn" if fraction >= .5 else "ok")
        locations = points[thin]
        stride = max(1, len(locations) // 24)
        result.update(min_wall_mm=min_wall, thin_area_percent=round(fraction, 4),
                      sampled_area_percent=round(coverage * 100, 4), thin_status=status,
                      thin_points_mm=locations[::stride][:24].round(3).tolist())
    return result


def report(path):
    return report_mesh(trimesh.load(path, force="mesh"))


def report_mesh(mesh, min_wall=None):
    faces = np.asarray(mesh.faces)
    data = {"bbox": mesh.bounds.tolist(), "extents": mesh.extents.tolist(), "faces": len(faces)}
    checks = {}
    edge_count, closed, consistent = edges_info(faces) if len(faces) else (0, False, False)
    data["watertight"] = bool(mesh.is_watertight and closed)
    data["winding_consistent"] = consistent
    data["shells"] = shells_count(mesh) if len(faces) else 0
    checks["watertight"] = check("ok" if data["watertight"] else "fail",
                                 "" if data["watertight"] else "у сетки есть открытые края")
    volume = float(mesh.volume) if data["watertight"] else None
    data["volume_mm3"] = round(abs(volume), 3) if volume is not None else None
    if not consistent:
        data["normals"] = "inconsistent"
        checks["normals"] = check("fail", "соседние грани ориентированы по-разному")
    elif volume is None:
        data["normals"] = "unknown"
        checks["normals"] = check("unavailable", "ориентацию нельзя определить у незамкнутой сетки")
    else:
        data["normals"] = "outward" if volume > 0 else "inward"
        checks["normals"] = check("ok" if volume > 0 else "fail",
                                  "" if volume > 0 else "нормали направлены внутрь: переверните грани")
    if data["watertight"]:
        euler = len(mesh.vertices) - edge_count + len(faces)
        data["genus"] = round((2 * data["shells"] - euler) / 2)
    else:
        data["genus"] = None
    if len(faces) > MAX_FACES:
        data["holes"], data["cavities"], data["wall"] = [], [], None
        checks["holes"] = check("unavailable", f"больше {MAX_FACES} граней: упростите сетку")
        checks["wall"] = check("unavailable", f"больше {MAX_FACES} граней: упростите сетку")
    elif not data["watertight"]:
        data["holes"], data["cavities"], data["wall"] = [], [], None
        checks["holes"] = check("unavailable", "дыры и стенки считаются только у замкнутой сетки")
        checks["wall"] = check("unavailable", "дыры и стенки считаются только у замкнутой сетки")
    else:
        found = find_holes(mesh)
        data["holes"] = [item for item in found if item["kind"] != "cavity"]
        # Одна полость видна в сечениях по всем трём осям: оставляем одну запись на центр.
        cavities = {}
        for item in (item for item in found if item["kind"] == "cavity"):
            cavities.setdefault(tuple(round(value) for value in item["center"]), item)
        data["cavities"] = list(cavities.values())
        through = sum(item["kind"] == "through" for item in data["holes"])
        checks["holes"] = check("ok", f"дыр {len(data['holes'])} (сквозных {through}), полостей {len(data['cavities'])}, "
                                      f"род поверхности {data['genus']}")
        sign = 1 if data["normals"] != "inward" else -1
        data["wall"] = wall_thickness(mesh, sign, min_wall)
        checks["wall"] = check("ok" if data["wall"] else "unavailable",
                               "" if data["wall"] else "лучи не нашли противоположную стенку")
    data["checks"] = checks
    return data


if __name__ == "__main__":
    print(json.dumps(report(sys.argv[1]), ensure_ascii=False))
