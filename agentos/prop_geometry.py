"""Собственные генераторы игровых моделей. Выполняются только Blender."""

import math
import random

import bmesh
import bpy
from mathutils import Vector

WOOD = "#795134"
METAL = "#475263"
STONE = "#848597"
GREEN = "#52783C"


class Prop:
    def __init__(self, spec, *, vary_palette=False):
        self.spec = spec
        self.rng = random.Random(spec["seed"])
        self.shade = random.Random(spec["seed"]).uniform(.83, 1.15) if vary_palette else 1
        self.mid = spec["style"] == "mid"
        self.sides = 14 if self.mid else 8
        self.materials = {}
        self.parts = set()
        self.objects = []

    def material(self, color):
        if color in self.materials:
            return self.materials[color]
        if len(self.materials) == 4:
            raise ValueError("Превышен бюджет материалов")
        mat = bpy.data.materials.new(color)
        rgb = [min(1, int(color[i : i + 2], 16) * self.shade / 255) for i in (1, 3, 5)]
        mat.diffuse_color = (
            *[v / 12.92 if v < 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb],
            1,
        )
        self.materials[color] = mat
        return mat

    def finish(self, obj, name, color):
        obj.name = name
        obj.data.materials.append(self.material(color))
        self.objects.append(obj)
        self.parts.add(name)
        return obj

    def mesh(self, name, verts, faces, color, smooth=False):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(verts, [], faces)
        bm = bmesh.new()
        bm.from_mesh(mesh)
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.to_mesh(mesh)
        bm.free()
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.collection.objects.link(obj)
        if smooth and self.mid:
            for face in mesh.polygons:
                face.use_smooth = len(face.vertices) == 4 or len(face.vertices) == 3
        return self.finish(obj, name, color)

    def box(self, name, pos, size, color):
        x, y, z = pos
        a, b, c = (v / 2 for v in size)
        verts = [
            (x + i * a, y + j * b, z + k * c)
            for k in (-1, 1)
            for j in (-1, 1)
            for i in (-1, 1)
        ]
        return self.mesh(
            name,
            verts,
            [
                (0, 2, 3, 1),
                (4, 5, 7, 6),
                (0, 1, 5, 4),
                (2, 6, 7, 3),
                (0, 4, 6, 2),
                (1, 3, 7, 5),
            ],
            color,
        )

    def loft(self, name, rings, color, sides=None, rugged=0.0, axis=(0, 0, 1)):
        count = sides or self.sides
        vertex = []
        direction = Vector(axis).normalized()
        u = direction.cross(Vector((0, 1, 0)))
        if u.length < 0.01:
            u = direction.cross(Vector((1, 0, 0)))
        u.normalize()
        v = direction.cross(u)
        for center, radius in rings:
            for i in range(count):
                theta = i * math.tau / count
                ripple = self.rng.uniform(1 - rugged, 1 + rugged)
                vertex.append(
                    Vector(center)
                    + (u * math.cos(theta) + v * math.sin(theta)) * radius * ripple
                )
        final = (len(rings) - 1) * count
        faces = [tuple(range(count - 1, -1, -1)), tuple(range(final, final + count))]
        faces.extend(
            (j + i, j + (i + 1) % count, j + (i + 1) % count + count, j + i + count)
            for j in range(0, final, count)
            for i in range(count)
        )
        return self.mesh(name, vertex, faces, color, smooth=True)

    def rod(self, name, a, b, r1, color, *, end=None, sides=None):
        direction = Vector(b) - Vector(a)
        return self.loft(
            name,
            [(a, r1), (b, r1 if end is None else end)],
            color,
            sides,
            axis=direction,
        )

    def blob(self, name, pos, scale, color, *, flat=False):
        bpy.ops.mesh.primitive_ico_sphere_add(
            subdivisions=3 if self.mid else 2, radius=1
        )
        obj = bpy.context.object
        for vertex in obj.data.vertices:
            for axis, factor in enumerate(scale):
                vertex.co[axis] = (
                    vertex.co[axis] * factor * self.rng.uniform(0.88, 1.12) + pos[axis]
                )
            if flat:
                vertex.co.z = max(vertex.co.z, 0)
        if self.mid:
            for face in obj.data.polygons:
                face.use_smooth = True
        return self.finish(obj, name, color)

    def tree(self):
        variant = self.spec["variant"]
        wood = "#B9A791" if variant == "birch" else WOOD
        pine = variant == "pine"
        ring = [
            ((0, 0, 0.05), 0.29),
            ((0.03, 0.01, 0.40), 0.24),
            ((-0.09, 0.04, 1.03), 0.17),
            ((0.10, -0.04, 1.64), 0.21),
            ((0.02, 0.03, 2.22), 0.12),
            ((-0.04, 0.05, 2.97), 0.045),
        ]
        self.loft("trunk", ring, wood, rugged=0.24 if variant == "oak" else 0.11)
        for i in range(7):
            a = i * math.tau / 7 + self.rng.uniform(-0.22, 0.22)
            x, y = math.cos(a), math.sin(a)
            self.loft(
                "roots",
                [
                    ((0, 0, 0.36), 0.14),
                    ((0.29 * x, 0.29 * y, 0.18), 0.12),
                    ((0.63 * x, 0.63 * y, 0.09), 0.073),
                    ((0.96 * x, 0.96 * y, 0.033), 0.025),
                ],
                wood,
                sides=6,
                rugged=0.16,
                axis=(x, y, 0.12),
            )
        palette = (GREEN, "#83A955", "#395C35")
        for i in range(11 if not pine else 7):
            angle = i * 2.39996
            z = 2.07 + 0.117 * i
            radius = (1.08 - 0.072 * i) if pine else (0.66 if i < 8 else 0.40)
            x, y = radius * math.cos(angle), radius * math.sin(angle)
            self.rod(
                "branches",
                (0.035, 0, z - 0.41),
                (x, y, z),
                0.105,
                wood,
                end=0.035,
                sides=7,
            )
            if pine:
                self.loft(
                    "canopy",
                    [
                        ((x * 0.32, y * 0.32, z - 0.09), radius),
                        ((x * 0.22, y * 0.22, z + 0.33), radius * 0.67),
                        ((x * 0.1, y * 0.1, z + 0.76), 0.035),
                    ],
                    palette[i % 3],
                    sides=10,
                    rugged=0.07,
                )
            else:
                self.blob(
                    "canopy", (x, y, z + 0.14), (0.54, 0.58, 0.48), palette[i % 3]
                )
        if variant == "oak":
            for pos in ((0.14, -0.14, 0.98), (-0.2, -0.02, 1.51), (0.23, 0.01, 1.84)):
                self.blob("trunk", pos, (0.135, 0.12, 0.16), wood)

    def bush(self):
        self.rod("trunk", (0, 0, 0), (0, 0, 0.56), 0.09, WOOD, end=0.045)
        for i in range(7):
            angle = i * 2.39996
            self.blob(
                "canopy",
                (0.4 * math.cos(angle), 0.32 * math.sin(angle), 0.46 + 0.03 * i),
                (0.36, 0.34, 0.35),
                GREEN if i % 2 else "#7C9B56",
            )

    def rock(self):
        shape = self.spec.get("rock_shape", "cluster")
        if shape == "spire":
            self.loft("spire", [((0, 0, 0), .46), ((.06, 0, .6), .35), ((.12, 0, 1.1), .06)],
                      STONE, rugged=.13)
            return
        if shape == "slab":
            for i, radius in enumerate((.62, .51, .43)):
                self.loft("strata", [((i*.04, 0, .12*i), radius), ((i*.04, 0, .12*i+.14), radius*.94)],
                          (STONE, "#666B81", "#A5A2AF")[i], rugged=.08)
            return
        self.blob("base_flat", (0, 0, 0.27), (0.73, 0.55, 0.56), STONE, flat=True)
        self.blob(
            "strata", (0.29, -0.14, 0.24), (0.43, 0.39, 0.31), "#666B81", flat=True
        )
        self.blob(
            "strata", (-0.46, 0.12, 0.22), (0.30, 0.38, 0.32), "#A5A2AF", flat=True
        )

    def mushroom(self):
        self.loft(
            "stem",
            [((0, 0, 0), 0.14), ((0.04, 0, 0.34), 0.11), ((0.02, 0.01, 0.74), 0.17)],
            "#D8BF9A",
        )
        self.loft(
            "cap",
            [
                ((0.02, 0, 0.61), 0.24),
                ((0, 0, 0.72), 0.49),
                ((0, 0, 0.88), 0.37),
                ((0, 0, 1.01), 0.045),
            ],
            "#BB5044",
        )
        for i in range(6):
            a = i * math.tau / 6
            self.blob(
                "spots",
                (0.27 * math.cos(a), 0.27 * math.sin(a), 0.91),
                (0.063, 0.06, 0.019),
                "#F1D9AE",
            )

    def crystal(self):
        for i in range(5):
            a = i * 2.39996
            x, y = 0.28 * math.cos(a), 0.28 * math.sin(a)
            h = 1 - 0.12 * i
            self.loft(
                "crystal",
                [
                    ((x * 0.65, y * 0.65, 0), 0.12),
                    ((x, y, h * 0.74), 0.145),
                    ((1.2 * x, 1.2 * y, h), 0.015),
                ],
                "#6676D4" if i % 2 else "#87ACC9",
                6,
            )

    def crate(self):
        self.box("box", (0, 0, 0.5), (0.95, 0.78, 0.94), WOOD)
        for x in (-0.44, 0.44):
            for y in (-0.37, 0.37):
                self.box("frame", (x, y, 0.5), (0.12, 0.11, 1), "#A27B4E")
        for y in (-0.415, 0.415):
            for slope in (-1, 1):
                self.rod(
                    "braces",
                    (-0.39, y, 0.12 if slope == 1 else 0.88),
                    (0.39, y, 0.88 if slope == 1 else 0.12),
                    0.047,
                    "#A27B4E",
                    sides=4,
                )
        self.rod(
            "handle", (-0.15, -0.47, 0.66), (0.15, -0.47, 0.66), 0.029, METAL, sides=6
        )

    def barrel(self):
        rings = [
            ((0, 0, 0), 0.35),
            ((0, 0, 0.16), 0.41),
            ((0, 0, 0.50), 0.46),
            ((0, 0, 0.82), 0.40),
            ((0, 0, 1), 0.34),
        ]
        self.loft("staves", rings, WOOD)
        for z in (0.2, 0.79):
            self.rod("hoops", (0, 0, z - 0.04), (0, 0, z + 0.04), 0.435, METAL)
        self.rod("bung", (0.14, 0, 0.97), (0.14, 0, 1.035), 0.069, "#BC9665")

    def chest(self):
        self.box("box", (0, 0, 0.28), (1.15, 0.72, 0.56), WOOD)
        rings = [((-0.52, 0, 0.54), 0.36), ((0.52, 0, 0.54), 0.36)]
        # Цилиндрическая крышка с плоской посадкой.
        lid = self.loft("lid", rings, "#A37549", 12, axis=(1, 0, 0))
        for vertex in lid.data.vertices:
            vertex.co.z = max(vertex.co.z, 0.52)
        bmesh_fix(lid)
        for x in (-0.36, 0.36):
            self.box("hinges", (x, 0.36, 0.54), (0.15, 0.10, 0.14), METAL)
        self.box("lock", (0, -0.38, 0.55), (0.16, 0.075, 0.16), "#C29A4C")

    def sword(self):
        self.loft(
            "sword",
            [((0, 0, 0.31), 0.105), ((0, 0, 0.86), 0.083), ((0, 0, 1.0), 0.012)],
            "#8AA5AB",
            4,
        )
        self.rod("handle", (0, 0, 0.02), (0, 0, 0.31), 0.045, WOOD)
        self.box("guard", (0, 0, 0.31), (0.37, 0.10, 0.066), "#C29A4C")

    def axe(self):
        self.rod("handle", (0, 0, 0), (0.015, 0, 0.92), 0.063, WOOD, end=0.05)
        self.blob("axe", (0.13, 0, 0.78), (0.27, 0.07, 0.22), "#8AA5AB")

    def shield(self):
        self.loft(
            "shield",
            [((0, -0.065, 0.49), 0.40), ((0, 0.06, 0.49), 0.37)],
            WOOD,
            12,
            axis=(0, 1, 0),
        )
        self.blob("boss", (0, -0.09, 0.49), (0.147, 0.08, 0.148), METAL)
        self.rod("handle", (-0.11, 0.10, 0.56), (0.11, 0.10, 0.56), 0.037, METAL)

    def staff(self):
        self.loft(
            "staff",
            [
                ((0, 0, 0), 0.06),
                ((0.05, 0, 0.6), 0.065),
                ((-0.02, 0, 1.32), 0.05),
                ((0.11, 0, 1.68), 0.075),
            ],
            WOOD,
            rugged=0.14,
        )
        self.blob("gem", (0.11, 0, 1.72), (0.13, 0.11, 0.16), "#7CABC8")

    def potion(self):
        self.loft(
            "bottle",
            [
                ((0, 0, 0), 0.24),
                ((0, 0, 0.13), 0.35),
                ((0, 0, 0.46), 0.30),
                ((0, 0, 0.63), 0.13),
                ((0, 0, 0.80), 0.13),
            ],
            "#477B6F",
        )
        self.rod("bung", (0, 0, 0.78), (0, 0, 0.93), 0.12, "#BE9159")
        self.rod("collar", (0, 0, 0.71), (0, 0, 0.78), 0.15, "#CBAF68")

    def lantern(self):
        self.box("frame", (0, 0, 0.09), (0.69, 0.69, 0.18), METAL)
        self.box("frame", (0, 0, 0.78), (0.69, 0.69, 0.15), METAL)
        for x in (-0.28, 0.28):
            for y in (-0.28, 0.28):
                self.box("frame", (x, y, 0.42), (0.065, 0.065, 0.67), METAL)
        for a in (0, math.pi / 2, math.pi, math.pi * 1.5):
            obj = self.box("panels", (0, 0, 0.42), (0.52, 0.022, 0.51), "#E7C892")
            for vertex in obj.data.vertices:
                x, y = vertex.co.x, vertex.co.y - 0.292
                vertex.co.x = x * math.cos(a) - y * math.sin(a)
                vertex.co.y = x * math.sin(a) + y * math.cos(a)
        self.rod("candle", (0, 0, 0.16), (0, 0, 0.43), 0.083, "#E7DAB8")
        self.blob("candle", (0, 0, 0.49), (0.048, 0.047, 0.103), "#DC8432")
        for x in (-0.16, 0.16):
            self.rod("handle", (x, 0, 0.83), (x, 0, 1.05), 0.033, METAL)
        self.rod("handle", (-0.16, 0, 1.05), (0.16, 0, 1.05), 0.033, METAL)

    def furniture(self, wide):
        x, y, z = (1.48, 0.78, 0.75) if wide else (0.54, 0.53, 0.54)
        if wide:
            self.box("top", (0, 0, z), (x, y, 0.10), WOOD)
        else:
            self.rod("top", (0, 0, z - 0.04), (0, 0, z + 0.04), x * 0.58, WOOD)
        count = 4 if wide else 3
        for i in range(count):
            phi = (i + 0.5) * math.tau / count
            a, b = math.cos(phi) * x * 0.52, math.sin(phi) * y * 0.52
            self.rod(
                "legs",
                (a, b, 0),
                (a * 0.75, b * 0.75, z - 0.02),
                0.065,
                "#A47752",
                sides=6,
            )

    def table(self):
        self.furniture(True)

    def stool(self):
        self.furniture(False)

    def chair(self):
        self.box("seat", (0, 0, 0.54), (0.54, 0.53, 0.085), WOOD)
        for x in (-0.22, 0.22):
            self.rod(
                "legs", (x, -0.20, 0), (x * 0.9, -0.19, 0.54), 0.045, WOOD, sides=6
            )
            self.rod(
                "back_posts", (x, 0.20, 0), (x * 0.9, 0.24, 1.0), 0.048, WOOD, sides=6
            )
        for z in (0.78, 0.93):
            self.box("backrest", (0, 0.23, z), (0.43, 0.066, 0.11), "#A47752")

    def fence(self):
        for i in range(7):
            self.box("pickets", ((i - 3) * 0.23, 0, 0.54), (0.14, 0.12, 1), WOOD)
        for z in (0.27, 0.69):
            self.box("rails", (0, 0.08, z), (1.64, 0.105, 0.12), "#A47752")

    def roof(self, halfwidth, height, halfdepth, rise, color):
        verts = [
            (-halfwidth, -halfdepth, height),
            (0, -halfdepth, height + rise),
            (halfwidth, -halfdepth, height),
            (-halfwidth, halfdepth, height),
            (0, halfdepth, height + rise),
            (halfwidth, halfdepth, height),
        ]
        self.mesh(
            "cover",
            verts,
            [(0, 1, 2), (3, 5, 4), (0, 3, 4, 1), (1, 4, 5, 2), (0, 2, 5, 3)],
            color,
        )

    def well(self):
        for layer in range(3):
            for i in range(12):
                a = (i + 0.5 * (layer % 2)) * math.tau / 12
                self.blob(
                    "stones",
                    (0.56 * math.sin(a), 0.56 * math.cos(a), 0.14 + 0.22 * layer),
                    (0.22, 0.21, 0.15),
                    STONE if i % 2 else "#A19FA3",
                )
        for x in (-0.51, 0.51):
            self.box("posts", (x, 0, 1.15), (0.13, 0.16, 1.32), WOOD)
        self.rod("winch", (-0.56, -0.01, 1.24), (0.56, -0.01, 1.24), 0.072, WOOD)
        self.rod("bucket", (0, -0.13, 0.49), (0, -0.13, 0.76), 0.18, WOOD, end=0.23)
        self.rod("winch", (0, -0.13, 0.76), (0, -0.025, 1.23), 0.022, WOOD)
        self.roof(0.79, 1.77, 0.62, 0.45, "#A85C40")

    def campfire(self):
        for i in range(9):
            a = i * math.tau / 9
            self.blob(
                "stones",
                (0.49 * math.cos(a), 0.49 * math.sin(a), 0.085),
                (0.15, 0.15, 0.11),
                STONE,
            )
        for i in range(4):
            a = i * math.tau / 4
            x, y = math.cos(a), math.sin(a)
            self.rod(
                "logs",
                (-0.31 * x, -0.31 * y, 0.10),
                (0.31 * x, 0.31 * y, 0.17),
                0.092,
                WOOD,
            )
        for i in range(5):
            x = (i - 2) * 0.105
            self.loft(
                "flame",
                [
                    ((x, 0, 0.13), 0.14),
                    ((x - 0.045, 0, 0.35), 0.10),
                    ((x + 0.05, 0, 0.61 - 0.053 * abs(i - 2)), 0.008),
                ],
                "#E2832E" if i % 2 else "#E9B644",
                5,
            )

    def house(self):
        self.box("walls", (0, 0, 0.57), (1.72, 1.38, 1.14), "#D2B082")
        self.roof(1.04, 1.09, 0.80, 0.59, "#A95B43")
        self.box("door", (0, -0.72, 0.34), (0.36, 0.08, 0.68), WOOD)
        for x in (-0.56, 0.56):
            self.box("windows", (x, -0.711, 0.65), (0.29, 0.07, 0.36), "#6A8490")
        self.box("chimney", (0.49, 0.25, 1.51), (0.23, 0.24, 0.62), "#A95B43")

    def sign(self):
        self.box("post", (0, 0, 0.73), (0.12, 0.12, 1.46), WOOD)
        for z, sign in ((1.36, 1), (1.12, -1)):
            self.box("board", (0, -0.08, z), (0.72, 0.10, 0.17), "#BA8C57")
            self.loft(
                "board",
                [((0.34 * sign, -0.08, z), 0.115), ((0.53 * sign, -0.08, z), 0.012)],
                "#BA8C57",
                4,
                axis=(1, 0, 0),
            )

    def bow(self):
        rings = [((x, 0, z), r) for x, z, r in
                 ((.10, 0, .013), (.16, .1, .018), (.12, .28, .023), (0, .5, .034),
                  (.12, .72, .023), (.16, .9, .018), (.10, 1., .013))]
        self.loft("limb", rings, WOOD)
        self.rod("string", (.1, 0, .009), (.1, 0, .991), .004, "#BCA380")

    def dagger(self):
        self.loft("blade", [((0, 0, .35), .12), ((0, 0, .58), .11), ((0, 0, .92), .008)], METAL, 4)
        self.rod("grip", (0, 0, 0), (0, 0, .35), .06, WOOD)
        self.box("guard", (0, 0, .34), (.32, .1, .055), METAL)

    def torch(self):
        self.rod("handle", (0, 0, 0), (0, 0, .76), .055, WOOD, end=.09)
        self.loft("flame", [((0, 0, .72), .10), ((0, 0, .86), .14), ((.05, 0, 1.15), .012)], "#E49038")

    def bed(self):
        self.box("frame", (0, 0, .22), (1, 2, .24), WOOD)
        self.box("quilt", (0, -.14, .37), (.95, 1.65, .14), "#54758E")
        self.blob("pillow", (0, .68, .43), (.39, .22, .11), "#CEC7B0")

    def shelf(self):
        for x in (-.46, .46):
            self.box("upright", (x, 0, .7), (.08, .35, 1.4), WOOD)
        for z in (.12, .55, .98, 1.38):
            self.box("shelf", (0, 0, z), (.92, .34, .055), "#A47852")

    def stump(self):
        self.loft("stump", [((0, 0, 0), .53), ((0, 0, .22), .37), ((.03, 0, .65), .32)], WOOD, rugged=.08)
        self.rod("rings", (.03, 0, .64), (.03, 0, .67), .29, "#BB9466")

    def tower(self):
        self.loft("walls", [((0, 0, 0), .68), ((0, 0, 1.75), .52), ((0, 0, 1.88), .65)], STONE)
        for i in range(8):
            angle = i * math.tau / 8
            self.box("merlon", (.53*math.cos(angle), .53*math.sin(angle), 1.97), (.22, .22, .23), STONE)
        self.box("door", (0, -.57, .32), (.3, .12, .64), WOOD)

    def gate(self):
        for x in (-.7, .7):
            self.rod("post", (x, 0, 0), (x, 0, 1.5), .13, WOOD)
        for i in range(8):
            x = (i-3.5)*.15
            self.box("plank", (x, 0, .61), (.14, .10, 1.22-.10*abs(x)), "#A27855")
        for z in (.25, .91):
            self.box("strap", (0, -.07, z), (1.19, .04, .075), METAL)

    def cart(self):
        self.box("bed", (0, 0, 0.54), (1.39, 0.89, 0.12), WOOD)
        for y in (-0.43, 0.43):
            self.box("sides", (0, y, 0.71), (1.38, 0.11, 0.31), "#A3784B")
            self.rod("handle", (-0.61, y, 0.52), (-1.15, y, 0.76), 0.064, WOOD)
        for y in (-0.54, 0.54):
            self.rod(
                "wheels",
                (0, y - 0.065, 0.30),
                (0, y + 0.065, 0.30),
                0.29,
                METAL,
                sides=12,
            )
            self.rod(
                "hubs",
                (0, y - 0.083, 0.30),
                (0, y + 0.083, 0.30),
                0.108,
                WOOD,
                sides=10,
            )


def bmesh_fix(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-6)
    bmesh.ops.dissolve_degenerate(bm, edges=list(bm.edges), dist=1e-6)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.to_mesh(obj.data)
    bm.free()
