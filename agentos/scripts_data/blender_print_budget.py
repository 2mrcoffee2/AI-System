"""Упрощение поверхности печати в песочнице с сохранением плоского основания."""

import bpy

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.wm.stl_import(filepath="/work/prepared.stl")
obj = bpy.context.object
obj.data.calc_loop_triangles()
count = len(obj.data.loop_triangles)
if count > 60000:
    modifier = obj.modifiers.new("Печатная сетка", "DECIMATE")
    modifier.ratio = 59000 / count
    bpy.ops.object.modifier_apply(modifier=modifier.name)
bpy.ops.wm.stl_export(filepath="/work/budget.stl", export_selected_objects=True)
