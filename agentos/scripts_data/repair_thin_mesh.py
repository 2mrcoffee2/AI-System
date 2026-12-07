"""Локальное добавление материала вокруг измеренных тонких точек. Только Docker."""

import json

import numpy as np
import vtk
from hollow_figurine import WORK, export, occupancy
from scipy import ndimage

BASE_HEIGHT = 2.0
BASE_TOLERANCE = .035


def protect_base(source_name, result_name):
    meshes = []
    for name in (source_name, result_name):
        reader = vtk.vtkSTLReader()
        reader.SetFileName(str(WORK / name))
        reader.Update()
        meshes.append(reader.GetOutput())
    bottom = meshes[0].GetBounds()[4]
    if abs(meshes[1].GetBounds()[4] - bottom) > .005:
        raise ValueError("Защита основания: сместилась нижняя плоскость.")
    for source, target in (meshes, meshes[::-1]):
        surface = vtk.vtkImplicitPolyDataDistance()
        surface.SetInput(target)
        for index in range(source.GetNumberOfPoints()):
            point = source.GetPoint(index)
            if point[2] <= bottom + BASE_HEIGHT and abs(surface.EvaluateFunction(point)) > BASE_TOLERANCE:
                raise ValueError("Защита основания: изменилась геометрия первых 2 мм.")


def main():
    settings = json.loads((WORK / "repair-settings.json").read_text())
    wall = settings["min_wall_mm"]
    protect = settings["protect_base"] and settings["extents"][2] > BASE_HEIGHT
    step = max(.08, wall / 7, max(settings["extents"]) / (245 if protect else 220))
    if step > wall / 3:
        raise ValueError("Тонкие зоны мельче допустимого разрешения вокселей.")
    mask, image = occupancy(step, "input.stl", padding=6)
    protected = 7 + int(np.ceil(BASE_HEIGHT / step)) if protect else 0
    original = mask[:protected].copy()
    reach = round(wall * 1.5 / step)
    distance = ndimage.distance_transform_edt(~mask, sampling=step)
    if settings["thin_area_percent"] >= 75:
        mask |= distance <= wall*.45
    else:
        for point in settings["thin_points_mm"]:
            x, y, z = np.round((np.array(point)-image.GetOrigin()) / step).astype(int)
            center = (z, y, x)
            if any(not 0 <= coord < limit for coord, limit in zip(center, mask.shape, strict=True)):
                continue
            region = tuple(slice(max(0, coord-reach), min(limit, coord+reach+1))
                           for coord, limit in zip(center, mask.shape, strict=True))
            grids = np.ogrid[region]
            near = sum(((axis-coord)*step)**2 for axis, coord in zip(grids, center, strict=True)) <= (wall*1.45)**2
            mask[region] |= near & (distance[region] <= wall*.45)
    mask[:protected] = original
    export(mask, image, "repair.stl", preserve_slices=protected,
           base_z=image.GetOrigin()[2] + 6 * step if protect else None)
    if protect:
        protect_base("input.stl", "repair.stl")


if __name__ == "__main__":
    main()
