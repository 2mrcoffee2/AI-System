"""Обёртка Blender, выполняемая исключительно внутри Docker."""

import runpy
import sys

import bpy

script, output = sys.argv[-2:]
runpy.run_path(script, run_name="__main__")

if output.endswith(".png"):
    bpy.context.scene.render.filepath = output
    bpy.context.scene.render.image_settings.file_format = "PNG"
    bpy.ops.render.render(write_still=True)
elif output.endswith(".glb"):
    bpy.ops.export_scene.gltf(filepath=output, export_format="GLB")
elif output.endswith(".stl"):
    bpy.ops.wm.stl_export(filepath=output)
else:
    raise ValueError("Неподдерживаемый формат")
