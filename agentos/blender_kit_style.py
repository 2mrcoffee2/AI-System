"""Палитра вершин, UV и раздельные слоты игрового экспорта в Blender."""

import bmesh
import bpy


def mark_slot(objects, index):
    for obj in objects:
        attr = obj.data.attributes.new("kit_slot", "INT", "FACE")
        attr.data.foreach_set("value", [index] * len(attr.data))


def palette(mesh):
    """Один материал с цветом каждого угла и проекцией вдоль нормали грани."""
    colors = [tuple(mat.diffuse_color) for mat in mesh.materials]
    layer = mesh.color_attributes.new("Color", "BYTE_COLOR", "CORNER")
    mesh.color_attributes.active_color = layer
    uv = mesh.uv_layers.new(name="UVMap")
    bounds = [(min(v.co[i] for v in mesh.vertices), max(v.co[i] for v in mesh.vertices)) for i in range(3)]
    for face in mesh.polygons:
        axis = max(range(3), key=lambda i: abs(face.normal[i]))
        axes = [i for i in range(3) if i != axis]
        color = colors[face.material_index]
        for loop in face.loop_indices:
            layer.data[loop].color = color
            point = mesh.vertices[mesh.loops[loop].vertex_index].co
            uv.data[loop].uv = [(point[i] - bounds[i][0]) / max(1e-8, bounds[i][1]-bounds[i][0]) for i in axes]
        face.material_index = 0
    mat = bpy.data.materials.new("Палитра персонажа")
    mat.use_nodes = True
    node = mat.node_tree.nodes.new("ShaderNodeVertexColor")
    node.layer_name = layer.name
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
