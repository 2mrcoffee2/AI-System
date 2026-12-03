"""Воксельная внутренняя полость с отверстием в основании. Выполняется в Docker."""

import json
from pathlib import Path

import numpy as np
import trimesh
import vtk
from scipy import ndimage
from vtk.util.numpy_support import numpy_to_vtk, vtk_to_numpy

WORK = Path("/work")


def occupancy(step):
    source = vtk.vtkSTLReader()
    source.SetFileName(str(WORK / "solid.stl"))
    source.Update()
    bounds = np.array(source.GetOutput().GetBounds()).reshape(3, 2)
    low = bounds[:, 0] - 3 * step
    count = (np.ceil((bounds[:, 1] - low) / step).astype(int) + 4).tolist()
    if np.prod(count, dtype=np.int64) > 32_000_000:
        raise ValueError("Превышен объём воксельной сетки полости")
    image = vtk.vtkImageData()
    image.SetOrigin(*low)
    image.SetSpacing(step, step, step)
    image.SetDimensions(*count)
    image.AllocateScalars(vtk.VTK_UNSIGNED_CHAR, 1)
    vtk_to_numpy(image.GetPointData().GetScalars())[:] = 1

    stencil = vtk.vtkPolyDataToImageStencil()
    stencil.SetInputConnection(source.GetOutputPort())
    stencil.SetOutputOrigin(image.GetOrigin())
    stencil.SetOutputSpacing(image.GetSpacing())
    stencil.SetOutputWholeExtent(image.GetExtent())
    stencil.Update()
    convert = vtk.vtkImageStencil()
    convert.SetInputData(image)
    convert.SetStencilConnection(stencil.GetOutputPort())
    convert.SetBackgroundValue(0)
    convert.Update()
    field = vtk_to_numpy(convert.GetOutput().GetPointData().GetScalars())
    return field.reshape(count[::-1]).astype(bool), image


def carve(mask, wall, step):
    distance = ndimage.distance_transform_edt(mask, sampling=step)
    labels, count = ndimage.label(distance >= wall + 0.5 * step)
    if not count:
        raise ValueError("Размер фигурки не позволяет вырезать полость с такой стенкой")
    sizes = np.bincount(labels.ravel())
    sizes[0] = 0
    cavity = labels == int(np.argmax(sizes))
    active = np.flatnonzero(cavity.any(axis=(1, 2)))
    if len(active) < 4:
        raise ValueError("Полость слишком мала для дренажа")
    # Выбираем центр наиболее широкой области рядом с основанием,
    # через которую действительно можно соединить полость снаружи.
    depth = int(np.clip(round(3.0 / step), 5, 15))
    floor = int(active[0])
    z = max(
        range(floor, min(floor + depth, int(active[-1]) + 1)),
        key=lambda index: cavity[index].sum(),
    )
    clearance = ndimage.distance_transform_edt(cavity[z])
    y, x = np.unravel_index(int(np.argmax(clearance)), clearance.shape)
    radius = min(1.45, float(clearance[y, x]) * 0.70 * step)
    if radius < 0.65:
        raise ValueError("В основании нет места для дренажного отверстия")
    gy, gx = np.ogrid[: mask.shape[1], : mask.shape[2]]
    bore = ((gy - y) * step) ** 2 + ((gx - x) * step) ** 2 <= radius**2
    cavity[: z + 1] |= bore
    return mask & ~cavity, radius * 2


def export(mask, image):
    # Небольшое сглаживание разрывает диагональные контакты клеток перед изоповерхностью.
    field = ndimage.gaussian_filter(mask.astype(np.float32), .62)
    scalars = numpy_to_vtk(np.ascontiguousarray(field.ravel()), deep=True)
    image.GetPointData().SetScalars(scalars)
    surface = vtk.vtkFlyingEdges3D()
    surface.SetInputData(image)
    surface.SetValue(0, 0.5)
    surface.Update()
    output = surface.GetOutput()
    if output.GetNumberOfPolys() > 125_000:
        reduce = vtk.vtkDecimatePro()
        reduce.SetInputData(output)
        reduce.PreserveTopologyOn()
        reduce.BoundaryVertexDeletionOff()
        reduce.SetTargetReduction(1 - 100_000 / output.GetNumberOfPolys())
        reduce.Update()
        output = reduce.GetOutput()
    vertices = vtk_to_numpy(output.GetPoints().GetData())
    faces = vtk_to_numpy(output.GetPolys().GetConnectivityArray()).reshape(-1, 3)
    mesh = trimesh.Trimesh(vertices, faces, process=True, validate=True)
    mesh.fix_normals()
    grounded = mesh.vertices[:, 2].min()
    mesh.vertices[:, 2] -= grounded
    if not mesh.is_volume or mesh.body_count != 1 or len(mesh.faces) > 200_000:
        raise ValueError(f"Полость: оболочек {mesh.body_count}, замкнута {mesh.is_watertight}, объём {mesh.volume:.2f} мм3")
    mesh.export(WORK / "hollow.stl")
    return float(mesh.volume)


def main():
    settings = json.loads((WORK / "figurine-settings.json").read_text())
    wall = settings["hollow_wall_mm"]
    step = max(0.20, settings["height_mm"] / 205)
    mask, image = occupancy(step)
    filled, bore = carve(mask, wall, step)
    volume = export(filled, image)
    solid_volume = float(trimesh.load(WORK / "solid.stl", force="mesh").volume)
    if not 0 < volume < solid_volume * 0.99:
        raise ValueError("Полость не уменьшила объём материала")
    report = {
        "wall_requested_mm": wall,
        "voxel_mm": step,
        "drain_mm": bore,
        "solid_volume_mm3": solid_volume,
        "hollow_volume_mm3": volume,
    }
    (WORK / "hollow-metrics.json").write_text(json.dumps(report))


if __name__ == "__main__":
    main()
