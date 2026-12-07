"""Палитровый атлас и раздельные слоты игрового экспорта в Blender."""

import math
from collections import Counter

import bmesh
import bpy
import numpy as np


def mark_slot(objects, index):
    for obj in objects:
        attr = obj.data.attributes.new("kit_slot", "INT", "FACE")
        attr.data.foreach_set("value", [index] * len(attr.data))


def palette(mesh):
    """Разместить изометрическую развёртку каждого треугольника в собственной ячейке."""
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.triangulate(bm, faces=list(bm.faces))
    bm.to_mesh(mesh)
    bm.free()
    colors = [tuple(mat.diffuse_color) for mat in mesh.materials]
    counts = Counter(face.material_index for face in mesh.polygons)
    grid = math.ceil(math.sqrt(len(colors)))
    atlas = np.ones((1024, 1024, 4), dtype=np.float32)
    for index, color in enumerate(colors):
        x, y = index % grid, index // grid
        atlas[y*1024//grid:(y+1)*1024//grid, x*1024//grid:(x+1)*1024//grid] = color
    image = bpy.data.images.new("AgentOS_BaseColor", width=1024, height=1024)
    # Буфер byte-изображения принимает значения sRGB.
    rgb = atlas[:, :, :3]
    rgb[:] = np.where(rgb <= .0031308, 12.92*rgb, 1.055*rgb**(1/2.4)-.055)
    image.pixels.foreach_set(atlas.ravel())
    image.filepath_raw = "/work/AgentOS_BaseColor.png"
    image.file_format = "PNG"
    image.save()
    image.pack()
    uv = mesh.uv_layers.active or mesh.uv_layers.new(name="UVMap")
    cursor = Counter()
    for face in mesh.polygons:
        index = face.material_index
        n = math.ceil(math.sqrt(counts[index]))
        cell = cursor[index]
        cursor[index] += 1
        x = (index % grid + .02 + .96*(cell % n)/n)/grid
        y = (index // grid + .02 + .96*(cell // n)/n)/grid
        a, b, c = [mesh.vertices[i].co for i in face.vertices]
        axis = (b-a).normalized()
        normal = axis.cross(c-a).normalized()
        points = [(0., 0.), ((b-a).length, 0.), ((c-a).dot(axis), (c-a).dot(normal.cross(axis)))]
        left = min(p[0] for p in points)
        span = max(max(p[0] for p in points)-left, points[2][1], 1e-12)
        scale = .90/(grid*n*span)
        for loop, (u, v) in zip(face.loop_indices, points, strict=True):
            uv.data[loop].uv = (x+(u-left)*scale, y+v*scale)
        face.material_index = 0
    mat = bpy.data.materials.new("AgentOS_Palette")
    mat.use_nodes = True
    node = mat.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    mat.node_tree.nodes.active = node
    shader = mat.node_tree.nodes.get("Principled BSDF")
    mat.node_tree.links.new(node.outputs["Color"], shader.inputs["Base Color"])
    mesh.materials.clear()
    mesh.materials.append(mat)


def export_slots(body, names):
    """Фильтр граней сохраняет UV, группы весов и модификатор скелета."""
    objects = []
    for index, name in enumerate(names):
        bm = bmesh.new()
        bm.from_mesh(body.data)
        slot = bm.faces.layers.int.get("kit_slot")
        unwanted = [f for f in bm.faces if f[slot] != index]
        bmesh.ops.delete(bm, geom=unwanted, context="FACES")
        if bm.faces:
            obj = body.copy()
            obj.data = body.data.copy()
            bm.to_mesh(obj.data)
            obj.name = name
            bpy.context.collection.objects.link(obj)
            objects.append(obj)
        bm.free()
    bpy.data.objects.remove(body, do_unlink=True)
    return objects
