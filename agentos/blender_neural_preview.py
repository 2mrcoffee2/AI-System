"""Фронтальный ракурс доведённой нейро-сетки. Выполняется в Blender."""

import sys

import bpy

sys.path.insert(0, "/work")

from blender_asset import camera, render

if __name__ == "__main__":
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath="/work/finished.glb")
    mesh = next(obj for obj in bpy.context.scene.objects if obj.type == "MESH")
    scene = bpy.context.scene
    scene.world = bpy.data.worlds.new("Белый фон")
    orient = camera(scene, mesh)
    if mesh.data.color_attributes.active_color:
        scene.display.shading.color_type = "VERTEX"
    scene.world.color = (1, 1, 1)
    orient((0, -1, .02))
    render(scene, "front.png")
