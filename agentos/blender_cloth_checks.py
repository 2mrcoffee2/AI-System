"""Измерение пересечений и деформации оболочек в Blender."""

import bpy
from mathutils.bvhtree import BVHTree
from mathutils.geometry import intersect_ray_tri


class Surface:
    def __init__(self, mesh):
        mesh.calc_loop_triangles()
        self.vertices = [vertex.co.copy() for vertex in mesh.vertices]
        self.faces = [tuple(triangle.vertices) for triangle in mesh.loop_triangles]
        self.areas = [triangle.area for triangle in mesh.loop_triangles]
        self.tree = BVHTree.FromPolygons(self.vertices, self.faces, all_triangles=True)

    def crosses(self, index, other, other_index):
        target = [other.vertices[i] for i in other.faces[other_index]]
        points = [self.vertices[i] for i in self.faces[index]]
        for start, end in zip(points, points[1:] + points[:1], strict=True):
            direction = end - start
            if direction.length_squared <= 1e-16:
                continue
            hit = intersect_ray_tri(*target, direction, start, True)
            if hit is not None and 1e-5 < (hit-start).dot(direction) / direction.length_squared < 1 - 1e-5:
                return True
        return False

    def intersections(self, other):
        return [(i, j) for i, j in self.tree.overlap(other.tree)
                if self is not other or i < j and not set(self.faces[i]).intersection(self.faces[j])
                if self.crosses(i, other, j) or other.crosses(j, self, i)]


def measure_cloth(body, objects, rig, scene):
    body_surface = Surface(body.data)
    reports = []
    layers = []
    for obj in objects:
        surface = Surface(obj.data)
        crossed_layers = {name: len(surface.intersections(previous)) for name, previous in layers}
        layers.append((obj.name, surface))
        body_crossings = surface.intersections(body_surface)
        area = sum(surface.areas)
        bad_area = sum(surface.areas[index] for index in {i for i, _ in body_crossings})
        edge_counts = {}
        for polygon in obj.data.polygons:
            for edge in polygon.edge_keys:
                edge_counts[edge] = edge_counts.get(edge, 0) + 1
        open_edges = sum(count != 2 for count in edge_counts.values())
        modifier = obj.modifiers.new("Измерение сгиба", "ARMATURE")
        modifier.object = rig
        try:
            scene.frame_set(16)
            graph = bpy.context.evaluated_depsgraph_get()
            vertices = obj.evaluated_get(graph).data.vertices
            stretch = max(((vertices[a].co-vertices[b].co).length / rest
                           for a, b in edge_counts
                           if (rest := (surface.vertices[a]-surface.vertices[b]).length) > 1e-7), default=1.)
        finally:
            scene.frame_set(1)
            obj.modifiers.remove(modifier)
        reports.append({"name": obj.name, "intersection_area_percent": round(100*bad_area/area, 4) if area else None,
                        "body_crossings": len(body_crossings), "self_crossings": len(surface.intersections(surface)),
                        "layer_crossings": {name: count for name, count in crossed_layers.items() if count}, "open_edges": open_edges, "max_bend_stretch": round(stretch, 4)})
    return reports
