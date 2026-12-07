"""Собственная библиотека процедурных частей. Выполняется только в Blender."""

import math
import random
from itertools import pairwise

import bmesh
import bpy
from character_body import BODY_WIDTHS
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

ORIGINAL = "Собственная работа проекта AgentOS"
SURFACES = {"cloth": (.91, 0), "leather": (.68, 0), "metal": (.32, .72),
            "wood": (.82, 0), "foliage": (.83, 0)}


class Parts:
    def __init__(self, body, marks, sheet):
        self.body = body
        self.marks = marks
        self.sheet = sheet
        self.h = sheet["body"]["height_m"]
        self.smooth = sheet["body"]["style"] == "mid"
        self.width = BODY_WIDTHS[sheet["body"]["build"]]
        self.materials = {}
        self.tree = KDTree(len(body.data.vertices))
        for vertex in body.data.vertices:
            self.tree.insert(vertex.co, vertex.index)
        self.tree.balance()
        self.objects = []
        self.sockets = {}
        self.shells = []
        self.body_surface = None

    def material(self, color, surface, zone=None):
        key = (color.upper(), surface, zone or surface)
        if key in self.materials:
            return self.materials[key]
        rgb = [int(color[i:i+2], 16) / 255 for i in (1, 3, 5)]
        linear = tuple(v / 12.92 if v <= .04045 else ((v + .055) / 1.055)**2.4 for v in rgb)
        roughness, metallic = SURFACES[surface]
        mat = bpy.data.materials.new(f"{zone or surface} {color}")
        mat.diffuse_color = (*linear, 1)
        mat.roughness, mat.metallic = roughness, metallic
        self.materials[key] = mat
        return mat

    def skin(self, obj, bone):
        groups = {}
        for vertex in obj.data.vertices:
            if bone:
                weights = [(bone, 1)]
            else:
                _, index, _ = self.tree.find(vertex.co)
                weights = [(self.body.vertex_groups[group.group].name, group.weight)
                           for group in self.body.data.vertices[index].groups]
            for name, weight in weights:
                if name not in groups:
                    groups[name] = obj.vertex_groups.new(name=name)
                groups[name].add([vertex.index], weight, "REPLACE")

    def mesh(self, name, verts, faces, material, bone=None, *, skin=True):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(verts, [], faces)
        bm = bmesh.new()
        bm.from_mesh(mesh)
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.to_mesh(mesh)
        bm.free()
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.collection.objects.link(obj)
        mesh.materials.append(material)
        for poly in mesh.polygons:
            poly.use_smooth = self.smooth
        if skin:
            self.skin(obj, bone)
        self.objects.append(obj)
        return obj

    def apply(self, obj, modifier):
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.modifier_apply(modifier=modifier.name)

    def solidify(self, obj, thickness, bone=None):
        modifier = obj.modifiers.new("Толщина ткани", "SOLIDIFY")
        modifier.thickness = thickness
        modifier.offset = 0
        self.apply(obj, modifier)
        self.skin(obj, bone)

    def garment(self, name, region, material, scale, offset=.012):
        """Повторить поверхность тела в пределах выкройки, с припуском."""
        mesh = self.body.data
        faces = [face for face in mesh.polygons if region(face.center)]
        indices = sorted({i for face in faces for i in face.vertices})
        mapping = {value: i for i, value in enumerate(indices)}
        gap = self.h * offset * scale
        if self.body_surface is None:
            self.body_surface = BVHTree.FromPolygons([v.co for v in mesh.vertices],
                                                     [tuple(p.vertices) for p in mesh.polygons])
        vertices = [mesh.vertices[i].co for i in indices]
        obj = self.mesh(name, vertices, [[mapping[i] for i in f.vertices] for f in faces], material, skin=False)
        for vertex, index in zip(obj.data.vertices, indices, strict=True):
            vertex.co += mesh.vertices[index].normal * gap
            for _ in range(2):
                target, normal, _, _ = self.body_surface.find_nearest(vertex.co)
                if target is None:
                    break
                signed = (vertex.co - target).dot(normal)
                if signed >= gap * .62:
                    break
                vertex.co += normal * (gap * .62 - signed)
        obj.data.update()
        if not self.smooth and len(obj.data.polygons) > 45:
            modifier = obj.modifiers.new("Крупные грани ткани", "DECIMATE")
            modifier.ratio = .34
            self.apply(obj, modifier)
        self.solidify(obj, self.h * .003)
        self.shells.append(obj)
        return obj

    def oval(self, name, center, radii, material, bone, rings=5, segments=10):
        bm = bmesh.new()
        bmesh.ops.create_uvsphere(bm, u_segments=segments, v_segments=rings, radius=1)
        bm.verts.index_update()
        verts = [center + Vector(tuple(a*b for a, b in zip(v.co, radii, strict=True))) for v in bm.verts]
        faces = [tuple(v.index for v in face.verts) for face in bm.faces]
        bm.free()
        return self.mesh(name, verts, faces, material, bone)

    def box(self, name, center, size, material, bone):
        verts = [center + Vector((x*size[0], y*size[1], z*size[2])) for x, y, z in (
            (-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1),
            (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1))]
        faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
        return self.mesh(name, verts, faces, material, bone)

    def beam(self, name, a, b, sizes, material, bone, segments=8):
        direction = (b - a).normalized()
        x = direction.cross(Vector((0, 0, 1)))
        if x.length < .001:
            x = direction.cross(Vector((0, 1, 0)))
        x.normalize()
        y = direction.cross(x)
        verts = [point + radius * (math.cos(i * math.tau / segments) * x + math.sin(i * math.tau / segments) * y)
                 for point, radius in zip((a, b), sizes, strict=True) for i in range(segments)]
        faces = [tuple(reversed(range(segments))), tuple(range(segments, 2 * segments))]
        faces += [(i, (i+1) % segments, (i+1) % segments + segments, i + segments) for i in range(segments)]
        return self.mesh(name, verts, faces, material, bone)

    def path(self, name, points, radius, material, bone):
        for start, end in pairwise(points):
            self.beam(name, start, end, (radius, radius), material, bone, segments=6)

    def size(self, x, y, z):
        return (x*self.h, y*self.h, z*self.h)

    def offset(self, mark, x=0, y=0, z=0):
        return self.marks[mark] + Vector(self.size(x, y, z))

    def head_cover(self, name, material, scale, opening, offset):
        center = self.marks["brow"]
        return self.garment(name, lambda v: v.z > opening(v, center), material, scale, offset)

    def hair_short(self, mat, p):
        return self.head_cover("Короткие волосы", mat, p["scale"],
                               lambda v, c: c.z + self.h * (.006 if v.y < c.y else -.029), .005)

    def hair_long(self, mat, p):
        return self.head_cover("Длинные волосы", mat, p["scale"],
                               lambda v, c: c.z + self.h * (.006 if v.y < c.y else -.076), .007)

    def hair_bun(self, mat, p):
        self.hair_short(mat, p)
        self.oval("Пучок", self.offset("crown", 0, .046, -.009), self.size(.031, .036, .031), mat, "Head")

    def hood(self, mat, p):
        return self.head_cover("Капюшон", mat, p["scale"],
                               lambda v, c: c.z + self.h * (.055 if v.y < c.y - self.h*.016 else -.087), .022)

    def helmet(self, mat, p):
        self.head_cover("Шлем", mat, p["scale"], lambda v, c: c.z + self.h*.006, .016)
        self.oval("Наносник", self.offset("brow", 0, -.010, -.014),
                  self.size(.007, .009, .023), mat, "Head", rings=3)

    def cap(self, mat, p):
        self.head_cover("Шапка", mat, p["scale"], lambda v, c: c.z + self.h*.008, .014)
        center = self.offset("brow", 0, -.041, .010)
        self.oval("Козырёк", center, self.size(.057, .055, .008), mat, "Head", rings=3)

    def torso(self, name, mat, p, sleeve, hem, offset):
        """Общая выпуклая огибающая с открытыми горловиной, подолом и манжетами."""
        mesh = self.body.data
        shoulder, elbow = (self.marks[key] for key in ("shoulderL", "elbowL"))
        floor = self.marks["hip"].z - self.h * hem
        collar = self.marks["collar"].z + self.h * .012
        cuff = shoulder.lerp(elbow, sleeve * 3).x
        gap = self.h * offset * p["scale"]
        margin = self.h * .055
        # Берём запас за линиями среза, чтобы не закрывать рукав поперёк руки.
        bm = bmesh.new()
        for vertex in mesh.vertices:
            point = vertex.co
            if floor-margin < point.z < collar+margin and abs(point.x) < cuff+margin:
                bm.verts.new(point)
        hull = bmesh.ops.convex_hull(bm, input=list(bm.verts))
        interior = {v for v in hull["geom_interior"] + hull["geom_unused"] if isinstance(v, bmesh.types.BMVert)}
        bmesh.ops.delete(bm, geom=list(interior), context="VERTS")
        center = Vector((0, 0, (floor + collar) / 2))
        # Аффинное расширение сохраняет выпуклость даже на узких фасетках.
        for vertex in bm.verts:
            delta = vertex.co - center
            vertex.co += Vector((delta.x * gap / cuff, delta.y * gap / (self.h * .075),
                                 delta.z * gap / ((collar - floor) / 2)))
        for origin, normal in (((0, 0, floor), (0, 0, -1)), ((0, 0, collar), (0, 0, 1)),
                               ((cuff, 0, 0), (1, 0, 0)), ((-cuff, 0, 0), (-1, 0, 0))):
            bmesh.ops.bisect_plane(bm, geom=[*bm.verts, *bm.edges, *bm.faces],
                                   plane_co=origin, plane_no=normal, dist=1e-7, clear_outer=True)
        bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=self.h*.0001)
        bmesh.ops.triangulate(bm, faces=list(bm.faces))
        bm.verts.index_update()
        verts = [v.co.copy() for v in bm.verts]
        faces = [tuple(v.index for v in face.verts) for face in bm.faces]
        border = [tuple(v.index for v in edge.verts) for edge in bm.edges if edge.is_boundary]
        bm.free()
        count = len(verts)
        verts += [center + (v - center) * 1.018 for v in verts]
        faces += [tuple(i + count for i in reversed(face)) for face in faces]
        faces += [(a, b, b + count, a + count) for a, b in border]
        obj = self.mesh(name, verts, faces, mat, skin=False)
        # Веса рукава непрерывно зависят от поперечной координаты. Подол следует тазу.
        groups = {key: obj.vertex_groups.new(name=key) for key in ("Hips", "Chest", "UpperArm.L", "UpperArm.R")}
        for i, vertex in enumerate(verts[:count]):
            arm = min(1., max(0., (abs(vertex.x) - shoulder.x * .55) / (cuff - shoulder.x * .55)))
            chest = min(1., max(0., (vertex.z - floor) / (collar - floor)))
            for group, weight in (("UpperArm.L" if vertex.x > 0 else "UpperArm.R", arm),
                                  ("Chest", (1 - arm) * chest), ("Hips", (1 - arm) * (1 - chest))):
                if weight:
                    groups[group].add([i, i + count], weight, "REPLACE")
        obj["torso_pattern"] = True
        self.shells.append(obj)
        return obj

    def tunic(self, mat, p):
        """Коробка-огибающая (проверенная, без самопересечений) + лёгкое
        притяжение к телу, чтобы ослабить вид плиты, не теряя гарантии зазора.

        Испробованные варианты (см. docs/3D_PROGRESS.md, C3.3): полный
        shrinkwrap-выбор по доминирующей кости (как в R9.4) у плеча/подмышки в
        A-позе давал самопересечение с рукой (5-15%) при любом радиусе
        исключения подмышки — слишком узкий не спасал руку, слишком широкий
        убирал зоны "sleeves"/"shoulders" из regions_percent. Парный сдвиг
        внутреннего и внешнего слоя одним вектором при коэффициенте 0.45
        убирал расхождение слоёв, но сама коробка в этой позе задевает себя у
        плеча (self_crossings 5-13 на balanced/feminine). Коэффициент 0.22 —
        максимум, при котором все 5 профилей проходят тест без
        самопересечений; визуальный эффект слабый, но стабильный.
        """
        upper = self.torso("Туника", mat, p, .198, .018, .020)
        margin = self.h * .014 * p["scale"]
        for vertex in upper.data.vertices:
            hit, location, normal, _index = self.body.closest_point_on_mesh(vertex.co)
            if hit:
                vertex.co += (location + normal * margin - vertex.co) * .22
        upper.data.update()
        self.skirt_shape("Подол туники", mat, p, .151 * p["scale"], .055)
        return upper

    def jacket(self, mat, p):
        self.torso("Куртка", mat, p, .266, .024, .016)
        self.path("Планка куртки", [self.offset("hip", 0, -.079, 0), self.offset("waist", 0, -.078, 0),
                                   self.offset("chest", 0, -.093, 0)], self.h*.005, mat, "Chest")

    def chest_armor(self, mat, p):
        return self.torso("Нагрудник", mat, p, .141, -.025, .027)

    def pauldron(self, mat, p):
        return self.oval("Наплечник", self.offset("shoulderL", 0, 0, .022),
                         self.size(.070*p["scale"], .062, .043), mat, "UpperArm.L", rings=4)

    def cloak(self, mat, p, length):
        left, right = self.marks["shoulderL"], self.marks["shoulderR"]
        top = (left.z + right.z) / 2 + self.h * .029
        width = left.x + self.h*.025
        length *= self.h * p["scale"]

        def drape(u, v):
            x = u * width * (1 + v*.43)
            # Больше объёма у плеч (малые v) за счёт выраженного изгиба по ширине,
            # чтобы плащ не читался плоской "простынёй" сзади.
            y = self.h * (.110 + .118*v - .031*u*u + .012*v*math.cos(4*math.pi*u)
                          + .052*(1-v)*abs(u))
            z = top - length*v - self.h*(.025*u*u + .016*v*abs(u))
            return Vector((x, y, z))

        columns, rows = (16, 12) if self.smooth else (8, 5)
        verts = [drape(i*2/columns - 1, j/rows) for j in range(rows+1) for i in range(columns+1)]
        faces = [(a, a+1, a+columns+2, a+columns+1)
                 for j in range(rows) for i in range(columns) for a in (j*(columns+1)+i,)]
        cloak = self.mesh("Плащ", verts, faces, mat, skin=False)
        self.solidify(cloak, self.h*.016, "Chest")
        self.shells.append(cloak)
        for side in ("L", "R"):
            start = self.offset("shoulder" + side, 0, .049, .019)
            end = self.offset("shoulder" + side, 0, -.034, .017)
            self.beam("Крепление плаща", start, end, (self.h*.022, self.h*.022), mat, "Chest")
        if p["leaves"]:
            self.cloak_leaves(p, drape)
            if self.smooth:
                self.cloak_clasp(p)
        return cloak

    def cloak_clasp(self, p):
        """Застёжка-лист на вороте: две перекрывающиеся створки поверх ткани."""
        mat = self.material(p["leaf_color"], "foliage")
        center = self.offset("neck", 0, -.058, -.006)
        for sign in (-1, 1):
            self.leaf(center + Vector((sign * self.h*.020, 0, 0)),
                      self.h * .055 * p["scale"], sign * .40, mat, "Neck")

    def cloak_short(self, mat, p):
        return self.cloak(mat, p, .36)

    def cloak_long(self, mat, p):
        return self.cloak(mat, p, .66)

    def leaf(self, center, size, angle, material, bone, *, normal=(0, 1, 0)):
        north = Vector((math.sin(angle), 0, math.cos(angle)))
        east = Vector((north.z, 0, -north.x))
        thick = Vector(normal) * size * .17
        verts = [center - north * size*.57, center - east * size*.37,
                 center + north * size*.62, center + east * size*.37,
                 center + thick, center - thick*.27]
        faces = [(i, (i+1) % 4, tip) for i in range(4) for tip in (4, 5)]
        return self.mesh("Лист", verts, faces, material, bone)

    def cloak_leaves(self, p, drape):
        rng = random.Random(self.sheet["seed"])
        mat = self.material(p["leaf_color"], "foliage")
        for i in range(p["leaf_count"]):
            row, column = divmod(i, 8)
            u = -0.91 + (column + rng.random()*.85) * .235
            v = (row + .25 + rng.random()*.7) / math.ceil(p["leaf_count"] / 8)
            center = drape(u, v) + Vector((0, self.h*.0045, 0))
            self.leaf(center, self.h * rng.uniform(.040, .076) * p["leaf_size"],
                      rng.uniform(-.93, .93), mat, "Chest")

        if self.sheet["body"].get("chunky"):
            for side, sign in (("L", 1), ("R", -1)):
                for index in range(3):
                    center = self.offset("shoulder" + side, sign * (.015 - index*.026),
                                         -.074 - index*.009, .030 - index*.012)
                    self.leaf(center, self.h * (.065 + index*.009), sign * (.65 - index*.20),
                              mat, "Chest", normal=(0, -1, 0))

    def leaf_wreath(self, mat, p):
        c = self.offset("brow", 0, 0, .036)
        radius = self.h * (.078 if self.sheet["body"]["chibi"] else .061)
        segments = 12
        points = [c + Vector((radius*math.sin(i*math.tau/segments), radius*math.cos(i*math.tau/segments), 0))
                  for i in range(segments)]
        self.path("Венок", [*points, points[0]], self.h*.006, mat, "Head")
        for i, point in enumerate(points):
            self.leaf(point, self.h*.036*p["scale"], (-1)**i * .43, mat, "Head")

    def belt(self, mat, p):
        z = self.marks["waist"].z - .025*self.h
        self.garment("Пояс", lambda v: abs(v.z-z) < self.h*.030 and abs(v.x) < self.h*.162*self.width,
                     mat, p["scale"], .026)
        self.box("Пряжка", Vector((0, -.093*self.h, z)), self.size(.022, .014, .018), mat, "Hips")

    def belt_pouch(self, mat, p):
        chunky = self.sheet["body"].get("chunky")
        center = self.offset("waist", (.122 if chunky else .096)*self.width, -.068, -.047)
        scale = 1.23 if chunky else 1
        self.oval("Поясная сумка", center, self.size(.042*p["scale"]*scale, .038*scale, .049*scale), mat, "Hips")
        self.box("Клапан сумки", center + Vector(self.size(0, -.023*scale, .028*scale)),
                 self.size(.034*scale, .014*scale, .019*scale), mat, "Hips")

    def hand_bag(self, mat, p):
        hand = self.grip("hand_bag", "L")
        corners = [hand + Vector(self.size(x, 0, z)) for x,z in ((-.028,-.050),(0,0),(.028,-.050))]
        self.path("Ручка сумки", corners, self.h*.006, mat, "Hand.L")
        self.oval("Ручная сумка", hand + Vector(self.size(0, 0, -.080)),
                  self.size(.045*p["scale"], .028, .041), mat, "Hand.L")

    def shoulder_bag(self, mat, p):
        center = self.offset("hip", .119*self.width, -.033, -.018)
        self.oval("Сумка через плечо", center, self.size(.057*p["scale"], .047, .060), mat, "Hips")
        start = self.offset("shoulderR", 0, -.027, .019)
        self.path("Ремень сумки", [start, self.offset("chest", 0, -.092, 0), center],
                  self.h*.008, mat, "Chest")

    def backpack(self, mat, p):
        center = self.offset("chest", 0, .090, -.062)
        self.oval("Рюкзак", center, self.size(.095*p["scale"], .065, .145), mat, "Chest")
        for side, sign in (("L", 1), ("R", -1)):
            self.path("Лямка", [center + Vector(self.size(sign*.055, 0, .10)),
                                self.offset("shoulder" + side, -sign*.03, 0, .018),
                                self.offset("chest", sign*.090, -.079, -.065),
                                center + Vector(self.size(sign*.064, 0, -.07))], self.h*.009, mat, "Chest")

    def trousers(self, mat, p):
        top = self.marks["hip"].z + .035*self.h
        return self.garment("Штаны", lambda v: self.h*.083 < v.z < top and abs(v.x) < self.h*.195,
                            mat, p["scale"], .006 if self.smooth else .022)

    def skirt_shape(self, name, mat, p, length, flare):
        center = self.marks["waist"]
        segments = 18
        verts = []
        for j in range(4):
            t = j / 3
            for i in range(segments):
                a = i * math.tau / segments
                pleat = 1 + (.045 if i % 2 else -.035) * t
                verts.append(center + Vector(self.size(
                    math.cos(a)*(.124*self.width + flare*t)*pleat,
                    math.sin(a)*(.090 + .05*t)*pleat,
                    -.02 - length*t,
                )))
        faces = [(j*segments+i, j*segments+(i+1)%segments, (j+1)*segments+(i+1)%segments, (j+1)*segments+i)
                 for j in range(3) for i in range(segments)]
        obj = self.mesh(name, verts, faces, mat, skin=False)
        self.solidify(obj, .005*self.h, "Hips")
        self.shells.append(obj)

    def skirt(self, mat, p):
        return self.skirt_shape("Юбка", mat, p, .28*p["scale"], .074)

    def kilt(self, mat, p):
        return self.skirt_shape("Килт", mat, p, .196*p["scale"], .046)

    def footwear(self, name, mat, p, top):
        return self.garment(name, lambda v: v.z < self.h*top, mat, p["scale"], .011)

    def boots(self, mat, p):
        boot = self.footwear("Сапоги", mat, p, .154)
        sole = self.material("#302724", "leather")
        for side in ("L", "R"):
            point = (self.marks["ball"+side] + self.marks["ankle"+side]) / 2
            point.z = self.h*.014
            self.oval("Подошва", point, self.size(.044, .085, .018), sole, "Foot."+side, rings=3)
        return boot

    def shoes(self, mat, p):
        return self.footwear("Ботинки", mat, p, .083)

    def hands(self, name, mat, p, gloves):
        def region(v):
            side = "L" if v.x > 0 else "R"
            wrist, elbow = self.marks["wrist"+side], self.marks["elbow"+side]
            axis = (wrist - elbow).normalized()
            progress = (v - wrist).dot(axis) / self.h
            return abs(v.x) > self.h*.22 and (-.021 < progress if gloves else -.125 < progress < -.022)

        return self.garment(name, region, mat, p["scale"], .012)

    def gloves(self, mat, p):
        return self.hands("Перчатки", mat, p, True)

    def bracers(self, mat, p):
        return self.hands("Наручи", mat, p, False)

    def grip(self, identifier, side, *, forearm=False):
        bone = ("LowerArm." if forearm else "Hand.") + side
        palm = self.marks["palm" + side]
        center = ((self.marks["elbow" + side] + self.marks["wrist" + side]) * .5 if forearm else palm)
        center -= Vector(self.size(0, .036 if forearm else .012, 0))
        anchor = center.copy()
        self.sockets[identifier] = {"bone": bone, "socket": list(center), "anchor": list(anchor),
                                    "eps_m": self.h*.004}
        return anchor

    def staff(self, mat, p):
        hand = self.grip("staff", "R")
        self.beam("Посох", hand + Vector(self.size(0, 0, -.48*p["scale"])),
                  hand + Vector(self.size(0, 0, .27*p["scale"])), (self.h*.014, self.h*.019), mat, "Hand.R")
        self.oval("Навершие", hand + Vector(self.size(0, 0, .28*p["scale"])),
                  self.size(.032, .029, .042), mat, "Hand.R", rings=4)

    def sword(self, mat, p):
        hand = self.grip("sword", "R")
        self.beam("Клинок", hand + Vector(self.size(0, 0, .033)),
                  hand + Vector(self.size(0, 0, .31*p["scale"])), (self.h*.030, self.h*.004), mat, "Hand.R", 4)
        self.beam("Рукоять", hand + Vector(self.size(0, 0, -.048)),
                  hand + Vector(self.size(0, 0, .037)), (self.h*.013, self.h*.013), mat, "Hand.R")
        self.box("Гарда", hand + Vector(self.size(0, 0, .04)), self.size(.042,.011,.009), mat, "Hand.R")

    def shield(self, mat, p):
        center = self.grip("shield", "L", forearm=True)
        self.oval("Щит", center, self.size(.141*p["scale"], .025, .171*p["scale"]), mat, "LowerArm.L", rings=4)
        self.oval("Умбон", center + Vector(self.size(0, -.024, 0)), self.size(.035,.019,.035), mat, "LowerArm.L")
        wrist = self.marks["wristL"]
        self.beam("Ремень щита", (wrist + self.marks["elbowL"]) * .5, center,
                  (self.h*.020, self.h*.023), mat, "LowerArm.L")

    def bow(self, mat, p):
        hand = self.grip("bow", "L")
        points = [hand + Vector(self.size(0, .09*(1-math.cos(i*.32)), i*.056*p["scale"])) for i in range(-4, 5)]
        self.path("Дуга лука", points, self.h*.010, mat, "Hand.L")
        string = self.material("#DDD2AB", "cloth")
        self.beam("Тетива", points[0], points[-1], (self.h*.0016, self.h*.0016), string, "Hand.L", 5)


    def beard(self, mat, _p):
        self.oval("Борода", self.offset("jaw", 0, -.048, -.013), self.size(.037, .023, .043), mat, "Head")

    def horns(self, mat, _p):
        for sign in (-1, 1):
            points = [self.offset("crown", sign*x, y, z) for x, y, z in
                      ((.032, .006, -.005), (.051, .008, .022), (.056, .001, .045))]
            self.path("Рог", points, self.h * .010, mat, "Head")

    def tail(self, mat, _p):
        points = [self.offset("hip", x, y, z) for x, y, z in
                  ((0, .05, -.018), (0, .16, -.053), (.019, .26, -.081), (.042, .31, -.043))]
        self.path("Хвост", points, self.h * .012, mat, "Hips")


# Идентификатор, слоты, индивидуальный бюджет и материал по умолчанию.
CATALOG = {
    "hair_short": (("hair",), 4000, "cloth", "#403026"),
    "hair_long": (("hair",), 5000, "cloth", "#403026"),
    "hair_bun": (("hair",), 4300, "cloth", "#403026"),
    "hood": (("headwear",), 5000, "cloth", "#435536"),
    "cap": (("headwear",), 4300, "cloth", "#445269"),
    "helmet": (("headwear",), 5000, "metal", "#748398"),
    "tunic": (("torso",), 6000, "cloth", "#795E46"),
    "jacket": (("torso",), 6500, "cloth", "#536580"),
    "chest_armor": (("torso",), 5600, "metal", "#6F7F90"),
    "pauldron": (("accessories",), 200, "metal", "#6F7F90"),
    "cloak_short": (("cloak",), 1700, "cloth", "#344B34"),
    "cloak_long": (("cloak",), 1700, "cloth", "#344B34"),
    "cloak_leaves": (("cloak",), 720, "foliage", "#718848"),
    "leaf_wreath": (("headwear", "accessories"), 450, "foliage", "#748447"),
    "belt": (("belt",), 4000, "leather", "#4D3227"),
    "belt_pouch": (("bag",), 220, "leather", "#684531"),
    "shoulder_bag": (("bag",), 300, "leather", "#684531"),
    "hand_bag": (("bag",), 3000, "leather", "#654630"),
    "backpack": (("bag", "accessories"), 400, "leather", "#684531"),
    "trousers": (("legs",), 7500, "cloth", "#4D4944"),
    "skirt": (("legs",), 400, "cloth", "#6E5347"),
    "kilt": (("legs",), 400, "cloth", "#815547"),
    "boots": (("footwear",), 4000, "leather", "#4D3227"),
    "shoes": (("footwear",), 3500, "leather", "#4D3227"),
    "gloves": (("hands",), 4000, "leather", "#654C3E"),
    "bracers": (("hands",), 4000, "leather", "#654C3E"),
    "staff": (("accessories",), 200, "wood", "#624330"),
    "sword": (("accessories",), 180, "metal", "#8796A0"),
    "shield": (("accessories",), 350, "wood", "#84593C"),
    "bow": (("accessories",), 230, "wood", "#815834"),
    "beard": (("accessories",), 260, "cloth", "#594434"),
    "horns": (("accessories",), 260, "leather", "#8F745C"),
    "tail": (("accessories",), 260, "leather", "#BA8267"),
}


def build_part(parts, spec, subset=None):
    """Собрать часть и записать фактические числа и происхождение."""
    identifier = spec["id"]
    slots, budget, surface, color = CATALOG[identifier]
    surface, color = spec["material"] or surface, spec["color"] or color
    material = parts.material(color, surface, "hair" if identifier.startswith("hair_") else None)
    start = len(parts.objects)
    if subset is None:
        getattr(parts, identifier)(material, spec)
    objects = parts.objects[start:] if subset is None else subset
    if socket := parts.sockets.get(identifier):
        anchor = Vector(socket["socket"])
        gaps = []
        for obj in objects:
            hit, point, normal, _ = obj.closest_point_on_mesh(anchor)
            if hit:
                delta = anchor - point
                gaps.append(0. if delta.dot(normal) <= 0 else delta.length)
        socket["distance_m"] = round(min(gaps), 6) if gaps else None
        socket["attached"] = bool(gaps) and min(gaps) <= socket["eps_m"]
    triangles = sum(sum(len(face.vertices) - 2 for face in obj.data.polygons) for obj in objects)
    return {"id": identifier, "slots": list(slots), "triangle_budget": budget, "triangles": triangles,
            "budget_ok": 0 < triangles <= budget, "material": material.name,
            "parameters": spec, "license": ORIGINAL}
