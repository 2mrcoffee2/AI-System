"""Четыре вида проверенного STL. Выполняется внутри Blender."""

import sys

import bpy

sys.path.insert(0, "/work")

from blender_asset import camera, render


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.stl_import(filepath="/work/print-preview.stl")
    obj = bpy.context.object
    material = bpy.data.materials.new("Печатная деталь")
    material.diffuse_color = (.19, .4, .57, 1)
    obj.data.materials.append(material)
    scene = bpy.context.scene
    scene.world = bpy.data.worlds.new("Студия")
    orient = camera(scene, obj)
    scene.world.color = (.74, .74, .74)
    for name, direction in (("preview.png", (1.15,-2.45,1.62)), ("back.png", (0,1,0)),
                            ("front.png", (0,-1,0)), ("side.png", (1,0,0))):
        orient(direction)
        render(scene, name)


if __name__ == "__main__":
    main()
