"""Фронтальная проекция цвета на вершины. Выполняется внутри Blender."""

from array import array

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree


def pixels_for(path):
    image = bpy.data.images.load(path, check_existing=False)
    try:
        width, height = image.size
        factor = min(1, 1024 / max(width, height))
        if factor < 1:
            width, height = max(1, round(width * factor)), max(1, round(height * factor))
            image.scale(width, height)
        pixels = array("f", [0]) * (width * height * 4)
        image.pixels.foreach_get(pixels)
    finally:
        bpy.data.images.remove(image)
    return width, height, pixels


def project_color(obj, path):
    width, height, pixels = pixels_for(path)
    alpha = any(value < .2 for value in pixels[3::4])

    def foreground(i):
        return pixels[i + 3] >= .5 and (alpha or min(pixels[i:i+3]) < .94)

    points = [(i % width, i // width) for i in range(width * height) if foreground(i*4)]
    if not points:
        return {"status": "missing", "reason": "Референс без видимого силуэта"}
    left, right = min(p[0] for p in points), max(p[0] for p in points)
    bottom, top = min(p[1] for p in points), max(p[1] for p in points)
    mesh = obj.data
    vertices = [obj.matrix_world @ vertex.co for vertex in mesh.vertices]
    low = [min(v[axis] for v in vertices) for axis in range(3)]
    high = [max(v[axis] for v in vertices) for axis in range(3)]
    span = [max(hi-lo, 1e-8) for lo, hi in zip(low, high)]
    scale = min((right-left+1)/span[0], (top-bottom+1)/span[2])
    bvh = BVHTree.FromPolygons(vertices, [tuple(face.vertices) for face in mesh.polygons])
    projected = {}
    for index, pos in enumerate(vertices):
        x = round((left+right)/2 + (pos.x - (low[0]+high[0])/2)*scale)
        y = round((bottom+top)/2 + (pos.z - (low[2]+high[2])/2)*scale)
        if not (0 <= x < width and 0 <= y < height and foreground((y*width+x)*4)):
            continue
        origin = Vector((pos.x, low[1] - span[1], pos.z))
        hit, _, _, _ = bvh.ray_cast(origin, Vector((0, 1, 0)))
        if hit is not None and abs(hit.y-pos.y) <= max(span)*.0001:
            i = (y*width+x)*4
            projected[index] = tuple(pixels[i:i+3])
    if not projected:
        return {"status": "missing", "reason": "Силуэт не покрыл видимые вершины"}
    tree = KDTree(len(projected))
    for index in projected:
        tree.insert(vertices[index], index)
    tree.balance()
    colors = mesh.color_attributes.new(name="ReferenceColor", type="FLOAT_COLOR", domain="POINT")
    mesh.color_attributes.active_color = colors
    for index, pos in enumerate(vertices):
        rgb = projected.get(index)
        if rgb is None:
            neighbors = tree.find_n(pos, min(4, len(projected)))
            weights = [1/max(distance, 1e-8) for _, _, distance in neighbors]
            rgb = [sum(projected[source][channel]*weight
                       for (_, source, _), weight in zip(neighbors, weights))/sum(weights)
                   for channel in range(3)]
        colors.data[index].color = (*rgb, 1)
    material = mesh.materials[0]
    material.use_nodes = True
    node = material.node_tree.nodes.new("ShaderNodeVertexColor")
    node.layer_name = colors.name
    shader = next(item for item in material.node_tree.nodes if item.type == "BSDF_PRINCIPLED")
    material.node_tree.links.new(node.outputs["Color"], shader.inputs["Base Color"])
    filled = len(vertices) - len(projected)
    return {"status": "approximated" if filled else "built", "method": "vertex_front",
            "projected_vertices": len(projected), "filled_vertices": filled,
            "reason": "Невидимые стороны достроены по ближайшим вершинам" if filled else "Фронтальная проекция"}
