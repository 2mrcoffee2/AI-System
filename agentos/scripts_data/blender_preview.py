"""Контрольный рендер экспортированного STL внутри Blender в Docker."""

import json
import math
import sys

import bpy
from mathutils import Vector


def render_stl(source, output):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.stl_import(filepath=source)
    scene = bpy.context.scene
    vertices = [obj.matrix_world @ vertex.co for obj in scene.objects if obj.type == "MESH"
                for vertex in obj.data.vertices]
    if not vertices or not all(math.isfinite(value) for vertex in vertices for value in vertex):
        raise ValueError("В STL нет конечной геометрии")
    low = Vector(tuple(min(vertex[axis] for vertex in vertices) for axis in range(3)))
    high = Vector(tuple(max(vertex[axis] for vertex in vertices) for axis in range(3)))
    extent = high - low
    if not extent.length:
        raise ValueError("STL имеет нулевой размер")

    # Нормализация действует только в контрольной сцене и упрощает настройку света.
    center, scale = (low + high) / 2, 4 / extent.length
    material = bpy.data.materials.new("Нейтральный")
    material.diffuse_color = (0.65, 0.69, 0.74, 1)
    for obj in scene.objects:
        if obj.type == "MESH":
            obj.location = (obj.location - center) * scale
            obj.scale *= scale
            obj.data.materials.clear()
            obj.data.materials.append(material)

    camera = bpy.data.objects.new("Контрольная камера", bpy.data.cameras.new("Контрольная камера"))
    scene.collection.objects.link(camera)
    camera.location = Vector((1, -1, 0.8)).normalized() * 8
    camera.rotation_euler = (-camera.location).to_track_quat("-Z", "Y").to_euler()
    camera.data.type = "ORTHO"
    camera.data.clip_start, camera.data.clip_end = 0.01, 32
    inverse = camera.rotation_euler.to_quaternion().inverted()
    projected = [inverse @ ((vertex - center) * scale) for vertex in vertices]
    camera.data.ortho_scale = 2.4 * max(max(abs(v.x), abs(v.y)) for v in projected)
    scene.camera = camera

    # Студийный свет Workbench работает на CPU и даёт нейтральное превью без материалов автора.
    scene.render.engine = "BLENDER_WORKBENCH"
    shading = scene.display.shading
    shading.light = "STUDIO"
    shading.color_type = "MATERIAL"
    shading.background_type = "WORLD"
    scene.world = bpy.data.worlds.new("Контрастный фон")
    scene.world.color = (0.035, 0.045, 0.065)
    shading.show_cavity = True
    scene.render.film_transparent = False
    scene.render.resolution_x = scene.render.resolution_y = 512
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = output
    bpy.ops.render.render(write_still=True)
    print(json.dumps({"extents": list(extent), "vertices": len(vertices)}))


if __name__ == "__main__":
    render_stl(*sys.argv[-2:])
