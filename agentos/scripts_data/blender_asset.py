"""Сборка игровых моделей. Этот модуль запускается только в контейнере Blender."""

import json
import math
from itertools import pairwise
from pathlib import Path

import bpy
from mathutils import Vector


class Builder:
    def __init__(self, spec):
        self.spec = spec
        self.parts = []
        self.bones = {}
        self.scale = spec["height_m"] / {"humanoid": 1.82, "robot": 1.48, "quadruped": 1.20}.get(spec["kind"], 1)
        self.width = {"slim": 0.83, "balanced": 1, "stocky": 1.25}[spec["build"]]
        self.sides = 8 if spec["style"] == "low_poly" else 16
        self.smooth = spec["style"] == "rounded"
        self.materials = {name: self.material(name, color) for name, color in {
            "Корпус": spec["primary"], "Ткань": spec["secondary"], "Отделка": spec["accent"],
            "Лицо": spec["face"], "Тёмные детали": "#17222C", "Блики": "#F1E8CA"}.items()}
        if spec.get("boot_color"):
            self.materials["Ботинки"] = self.material("Ботинки", spec["boot_color"])

    @staticmethod
    def material(name, hex_color):
        srgb = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        color = tuple(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in srgb) + (1,)
        material = bpy.data.materials.new(name)
        material.diffuse_color = color
        material.use_nodes = True
        shader = material.node_tree.nodes.get("Principled BSDF")
        shader.inputs["Base Color"].default_value = color
        shader.inputs["Roughness"].default_value = 0.54
        return material

    def finish(self, name, material, bone=None):
        obj = bpy.context.object
        obj.name = name
        obj.data.materials.append(list(self.materials.values())[material])
        for poly in obj.data.polygons:
            poly.use_smooth = self.smooth
        if bone:
            obj.vertex_groups.new(name=bone).add(range(len(obj.data.vertices)), 1, "REPLACE")
        self.parts.append(obj)
        return obj

    def ball(self, name, center, radii, mat, bone=None):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=self.sides, ring_count=self.sides // 2, location=center)
        obj = self.finish(name, mat, bone)
        obj.scale = radii
        return obj

    def box(self, name, center, size, mat, bone=None, bevel=0.02):
        bpy.ops.mesh.primitive_cube_add(size=1, location=center)
        obj = self.finish(name, mat, bone)
        obj.dimensions = size
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        for poly in obj.data.polygons:
            poly.use_smooth = False
        if bevel:
            modifier = obj.modifiers.new("Фаска", "BEVEL")
            modifier.width = min(bevel, min(size) * 0.25)
            modifier.segments = 2 if self.smooth else 1
            bpy.ops.object.modifier_apply(modifier=modifier.name)
        return obj

    def ring_mesh(self, name, circles, mat, weights=None):
        """Сшитые поперечные кольца с закрытыми концами."""
        n = self.sides
        vertices = [tuple(center + u * math.cos(2 * math.pi * k / n) + v * math.sin(2 * math.pi * k / n))
                    for center, u, v in circles for k in range(n)]
        faces = [tuple(reversed(range(n)))]
        for index in range(len(circles) - 1):
            a, b = index * n, (index + 1) * n
            faces.extend((a + k, a + (k + 1) % n, b + (k + 1) % n, b + k) for k in range(n))
        faces.append(tuple(range(len(vertices) - n, len(vertices))))
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(vertices, [], faces)
        mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.collection.objects.link(obj)
        bpy.context.view_layer.objects.active = obj
        self.finish(name, mat)
        if weights:
            groups = {}
            for index, row in enumerate(weights):
                for bone, value in row.items():
                    if bone not in groups:
                        groups[bone] = obj.vertex_groups.new(name=bone)
                    groups[bone].add(range(index * n, index * n + n), value, "REPLACE")
        return obj

    def torso(self, name, rings, mat, bone=None):
        circles = [(Vector((0, 0, z)), Vector((x, 0, 0)), Vector((0, y, 0))) for z, x, y in rings]
        return self.ring_mesh(name, circles, mat, [{bone: 1}] * len(rings) if bone else None)

    def limb(self, name, nodes, radii, mat, joints=None):
        a, b, c = map(Vector, nodes)
        direction = (c - a).normalized()
        u = direction.cross(Vector((0, 1, 0))).normalized()
        v = direction.cross(u)
        centers = (a, a.lerp(b, 0.48), a.lerp(b, 0.83), b, b.lerp(c, 0.19), b.lerp(c, 0.62), c)
        upper, middle, lower = radii
        sizes = (upper * 0.82, upper, middle * 1.1, middle, middle, lower * 1.12, lower)
        weights = None
        if joints:
            hi, lo = joints
            weights = [{hi: 1}, {hi: 1}, {hi: 0.83, lo: 0.17}, {hi: 0.5, lo: 0.5},
                       {hi: 0.16, lo: 0.84}, {lo: 1}, {lo: 1}]
        return self.ring_mesh(name, [(p, u * r, v * r) for p, r in zip(centers, sizes)], mat, weights)

    def beam(self, name, start, end, radius, mat, taper=1, bone=None):
        a, b = map(Vector, (start, end))
        bpy.ops.mesh.primitive_cone_add(vertices=self.sides, radius1=radius, radius2=radius * taper,
                                       depth=(b - a).length, location=(a + b) / 2)
        obj = self.finish(name, mat, bone)
        obj.rotation_euler = (b - a).to_track_quat("Z", "Y").to_euler()
        return obj

    def humanoid(self):
        s, w = self.spec, self.width
        self.bones.update(root=((0, 0, 0.08), (0, 0, 0.35), None),
                          pelvis=((0, 0, 0.86), (0, 0, 1.03), "root"),
                          chest=((0, 0, 1.03), (0, 0, 1.47), "pelvis"),
                          head=((0, 0, 1.47), (0, 0, 1.76), "chest"))
        jacket = s["outfit"] in {"jacket", "armor"}
        self.torso("Куртка" if jacket else "Торс", [(0.91, 0.18*w, 0.105), (1.03, 0.195*w, 0.137),
                   (1.22, 0.19*w, 0.128), (1.37, 0.265*w, 0.151), (1.45, 0.206*w, 0.12),
                   (1.48, 0.12*w, 0.095)], 0, "chest")
        self.ball("Таз", (0, 0, 0.98), (0.204*w, 0.127, 0.126), 1, "pelvis")
        self.beam("Шея", (0, 0, 1.42), (0, 0, 1.60), 0.075, 3, bone="head")
        h = s["head_size"]
        fox = s.get("species") == "fox"
        if fox:
            self.fox_features(h)
        else:
            self.ball("Голова", (0, 0, 1.657), (0.152*h, 0.129*h, 0.154*h), 3, "head")
            if s["mask"]:
                self.ball("Маска", (0, -0.069*h, 1.62), (0.128*h, 0.064*h, 0.097*h), 4, "head")
                self.box("Фильтр маски", (0, -0.136*h, 1.602), (0.089*h, 0.04, 0.044), 2, "head", .012)
            else:
                self.ball("Нос", (0, -0.107*h, 1.635), (.029*h, .031, .032*h), 3, "head")
                self.box("Рот", (0, -0.105*h, 1.592), (.065*h, .018, .009), 4, "head", .003)
            for sign in (-1, 1):
                x = sign * 0.059 * h
                self.ball("Глаз", (x, -0.102*h, 1.701), (0.027*h, 0.017, 0.016*h), 5, "head")
                self.ball("Зрачок", (x, -0.117*h, 1.702), (0.010*h, 0.006, 0.011*h), 4, "head")
                self.ball("Ухо", (sign*.13*h, 0, 1.655), (.022, .036, .05*h), 3, "head")
        if jacket or s["outfit"] == "overalls":
            self.box("Молния", (0, -0.139, 1.22), (.018, .025, .365), 2, "chest", .008)
            for sign in (-1, 1):
                self.box("Карман", (sign*.115*w, -.132, 1.13), (.094, .041, .1), 1, "chest", .015)
        if s["backpack"]:
            self.box("Рюкзак", (0, .192, 1.225), (.37*w, .22, .43), 1, "chest", .056)
            self.box("Клапан рюкзака", (0, .309, 1.315), (.29*w, .042, .15), 2, "chest", .025)
        if s["outfit"] == "armor":
            for index in range(3):
                self.box("Пластина нагрудника", (0,-.134,1.15 + index*.077), (.29*w + index*.039,.07,.073),
                         2 if index == 2 else 0,"chest",.019)
        if s.get("visor"):
            self.box("Поднятое забрало", (0,-.098,1.784), (.26*h,.143,.067), 2, "head", .025)
        if s.get("shoulder") in {"left","right"}:
            sign = -1 if s["shoulder"] == "left" else 1
            self.box("Асимметричный наплечник", (sign*.255*w,0,1.408), (.218,.23,.159), 2, "chest", .041)
        if s.get("satchel"):
            self.torso("Ремень", [(1.011,.20*w,.141),(1.064,.20*w,.141)],4,"pelvis")
            self.box("Поясная сумка", (.154*w,-.147,1.03), (.14,.11,.16), 1, "pelvis", .025)
            self.box("Клапан сумки", (.154*w,-.203,1.079), (.124,.028,.065), 2, "pelvis", .015)
        for sign, suffix in ((-1, ".L"), (1, ".R")):
            self.human_limbs(sign, suffix)

    def fox_features(self, head_size):
        h = .78 + .45 * head_size
        self.ball("Лисья голова", (0, 0, 1.657), (.197*h, .146*h, .164*h), 0, "head")
        self.ball("Лисья морда", (0, -.131*h, 1.657-.056*h), (.126*h, .116*h, .085*h), 5, "head")
        self.ball("Нос", (0, -.239*h, 1.657-.043*h), (.049*h, .026*h, .03*h), 4, "head")
        for sign in (-1, 1):
            x = sign*.083*h
            self.ball("Глаз", (x, -.119*h, 1.657+.044*h), (.035*h, .024*h, .026*h), 5, "head")
            self.ball("Зрачок", (x, -.141*h, 1.657+.044*h), (.015*h, .012*h, .019*h), 4, "head")
            # Anchor the ears inside the head, including at the smallest allowed head size.
            self.beam("Лисье ухо", (sign*.103*h, .008*h, 1.657+.094*h),
                      (sign*.175*h, .011*h, 1.657+.279*h), .087*h, 0, .02, "head")
            self.beam("Внутреннее ухо", (sign*.106*h, -.051*h, 1.657+.117*h),
                      (sign*.166*h, -.006*h, 1.657+.25*h), .053*h, 5, .04, "head")
        tail = self.limb("Лисий хвост", ((0,.105,.99), (.10,.39,.83), (.29,.62,1.06)), (.063,.122,.041), 0)
        tail.vertex_groups.new(name="pelvis").add(range(len(tail.data.vertices)), 1, "REPLACE")
        self.ball("Светлый кончик хвоста", (.272,.595,1.045), (.087,.095,.08), 5, "pelvis")

    def human_limbs(self, sign, suffix):
        s, w = self.spec, self.width
        arm = "upper_arm" + suffix, "forearm" + suffix
        shoulder = (sign*.222*w, 0, 1.375)
        hand_z = 1.375 - .52*s["limb_length"]
        elbow = (sign*(.25*w + .113), -.015, (1.375 + hand_z)/2)
        hand = (sign*(.26*w + .146), -.025, hand_z)
        if s["pose"] in {"a_pose", "t_pose"}:
            drop = .0 if s["pose"] == "t_pose" else .265
            elbow = (shoulder[0] + sign*.25, 0, shoulder[2] - drop*.48)
            hand = (shoulder[0] + sign*.50*s["limb_length"], 0, shoulder[2] - drop)
        self.bones[arm[0]] = (shoulder, elbow, "chest")
        self.bones[arm[1]] = (elbow, hand, arm[0])
        self.limb("Сшитый рукав" + suffix, (shoulder, elbow, hand), (.093, .069, .046), 0, arm)
        self.ball("Перчатка" + suffix, (hand[0], hand[1], hand[2]-.035), (.052, .041, .072), 4, arm[1])
        leg = "thigh" + suffix, "shin" + suffix
        ankle = (sign*.139*w, 0, .13)
        knee = (sign*.129*w, -.035*s["limb_length"], .526)
        hip = (sign*.116*w, .01, .955)
        self.bones[leg[0]] = (hip, knee, "pelvis")
        self.bones[leg[1]] = (knee, ankle, leg[0])
        self.limb("Брюки" + suffix, (hip, knee, ankle), (.105, .08, .051), 1, leg)
        self.box(("Ботинок" if s["boots"] else "Туфля") + suffix, (ankle[0], -.041, .081),
                 (.124, .252, .16 if s["boots"] else .092), 6 if s.get("boot_color") else 4, leg[1], .034)
        if s["boots"]:
            self.box("Подошва" + suffix, (ankle[0], -.046, .031), (.137, .256, .052), 2, leg[1], .015)
        if s["backpack"]:
            self.box("Лямка" + suffix, (sign*.136*w, -.14, 1.295), (.034, .034, .29), 1, "chest", .012)

    def robot(self):
        s, w = self.spec, self.width
        self.box("Коробчатый корпус", (0, 0, .71), (.6*w, .36, .49), 0, bevel=.052)
        self.box("Панель корпуса", (0, -.187, .74), (.38*w, .038, .255), 4, bevel=.026)
        for i in range(3):
            self.box("Индикатор", ((i-1)*.103*w, -.214, .75), (.059, .026, .077), 2 if i != 1 else 5)
        self.beam("Шарнир головы", (0, 0, .9), (0, 0, 1.08), .115, 1)
        h = s["head_size"]
        self.box("Голова", (0, 0, 1.121), (.38*h, .279*h, .255*h), 0, bevel=.05)
        self.box("Визор", (0, -.135*h, 1.131), (.31*h, .058, .119*h), 4)
        for sign in (-1, 1):
            self.box("Глаз диод", (sign*.089*h, -.168*h, 1.135), (.058, .024, .042), 2)
            shoulder = (sign*(.3*w+.05), 0, .844)
            elbow = (sign*(.3*w+.164*s["limb_length"]), -.016, .64)
            wrist = (sign*(.3*w+.21*s["limb_length"]), -.137 if s["pose"] == "ready" else -.025, .435)
            for joint in (shoulder, elbow):
                self.ball("Поворотный шарнир", joint, (.078, .078, .076), 4)
            self.beam("Верхняя тяга", shoulder, elbow, .054, 1)
            self.beam("Нижняя тяга", elbow, wrist, .058, 0)
            for offset in (-.027, .027):
                self.box("Палец захвата", (wrist[0]+offset, wrist[1], wrist[2]-.024), (.033, .079, .098), 2)
            x = sign*.177*w
            self.beam("Нога", (x, 0, .16), (x, 0, .51), .085, 1)
            self.box("Опора", (x, -.047, .08), (.21*w, .33, .15), 0, bevel=.04)
        for i in range(s["antennae"]):
            x = (i-(s["antennae"]-1)/2)*.126
            start = (x, .035, 1.212 + .025*h)
            tip = (x*1.42, .034, 1.474 + .033*(i % 2))
            self.beam("Антенна", start, tip, .017, 4, .65)
            self.ball("Наконечник", tip, (.036, .036, .036), 2)
        if s["backpack"]:
            self.box("Батарейный блок", (0, .22, .73), (.39*w, .15, .35), 1, bevel=.04)

    def quadruped(self):
        s, w = self.spec, self.width
        self.ball("Тело", (0, .075, .604), (.255*w, .501, .248), 0)
        self.ball("Грудь", (0, -.264, .645), (.25*w, .269, .283), 0)
        self.ball("Нагрудное пятно", (0, -.434, .6), (.151*w, .113, .204), 1)
        h = s["head_size"]
        self.ball("Голова", (0, -.399, .823), (.246*h, .25*h, .22*h), 0)
        self.ball("Морда", (0, -.593, .748), (.169*h, .204*h, .12*h), 3)
        self.ball("Нос", (0, -.778, .775), (.072*h, .034, .047*h), 4)
        for sign in (-1, 1):
            x = sign*.157*h
            self.ball("Глаз", (x, -.588, .879), (.051*h, .024, .044*h), 5)
            self.ball("Зрачок", (x, -.61, .88), (.021*h, .009, .03*h), 4)
            if s["ears"] == "round":
                self.ball("Округлое ухо", (sign*.192*h, -.359, 1.018), (.097, .059, .101), 2)
            else:
                tip = (sign*.248*h, -.354, 1.25 if s["ears"] == "long" else 1.153)
                self.beam("Ухо", (sign*.176*h, -.378, .934), tip, .094, 0, .03)
                self.beam("Внутреннее ухо", (sign*.178*h, -.453, .962),
                          (tip[0]*.97, -.390, tip[2]-.038), .049, 2, .06)
            if s["horns"]:
                self.beam("Рог", (sign*.103*h, -.347, .992), (sign*.155*h, -.288, 1.177), .044, 5, .06)
            for index, y in enumerate((-.276, .393)):
                x = sign*.189*w
                shift = sign*(.1 if s["pose"] == "stride" else .02) * (1 if index == 0 else -1)
                paw = (x+sign*.022, y+shift, .095)
                self.limb("Лапа", ((x, y, .596), (x, y + .085*(1 if index else -1), .31), paw),
                          (.119, .078, .068), 0)
                self.ball("Стопа", (paw[0], paw[1]-.045, .069), (.096, .119, .068), 1)
        if s["tail"] != "none":
            long_tail = s["tail"] in {"long", "tufted"}
            tip = (.24, 1.08 if long_tail else .79, .8 if long_tail else .67)
            self.limb("Хвост", ((0, .438, .626), (.095, .707, .573), tip), (.129, .118, .056), 0)
            if s["tail"] == "tufted":
                self.ball("Кисточка хвоста", tip, (.096, .124, .087), 2)

    def prop(self):
        kind = self.spec["kind"]
        if kind == "lantern":
            self.box("Основание фонаря", (0, 0, .095), (.56, .5, .17), 0, bevel=.043)
            self.box("Световая вставка", (0, 0, .4), (.37, .345, .47), 2, bevel=.045)
            for x in (-.212, .212):
                for y in (-.186, .186):
                    self.beam("Стойка", (x, y, .145), (x, y, .659), .032, 1)
            self.torso("Крышка", [(.625, .295, .277), (.7, .25, .233), (.793, .113, .111)], 0)
            a = [(math.cos(math.pi*i/12)*.135, 0, .787+math.sin(math.pi*i/12)*.173) for i in range(13)]
            for start, end in pairwise(a):
                self.beam("Ручка фонаря", start, end, .026, 1)
        elif kind == "crate":
            self.box("Ящик", (0, 0, .4), (.9, .62, .8), 0, bevel=.028)
            for z in (.09, .71):
                self.box("Усиление", (0, 0, z), (.96, .67, .105), 1)
            for x in (-.363, .363):
                self.box("Планка", (x, -.32, .4), (.12, .035, .642), 2)
        elif kind == "barrel":
            self.torso("Бочка", [(0, .3, .3), (.24, .397, .397), (.53, .414, .414), (.91, .31, .31)], 0)
            for z in (.18, .71):
                self.torso("Обод", [(z, .396, .396), (z+.083, .396, .396)], 1)
        else:
            self.beam("Ствол", (0, 0, 0), (.027, .01, .65), .083, 1, .56)
            for z, radius in ((.26, .36), (.48, .285), (.66, .21)):
                self.beam("Крона", (0, 0, z), (.025, 0, z+.34), radius, 0, .08)

    def assemble(self):
        kind = self.spec["kind"]
        {"humanoid": self.humanoid, "robot": self.robot, "quadruped": self.quadruped}.get(kind, self.prop)()
        bpy.ops.object.select_all(action="DESELECT")
        for part in self.parts:
            part.select_set(True)
        bpy.context.view_layer.objects.active = self.parts[0]
        bpy.ops.object.join()
        mesh = bpy.context.object
        mesh.name = self.spec["name"]
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
        for vertex in mesh.data.vertices:
            vertex.co *= self.scale
        # Центр основания совпадает с началом координат и осью вращения.
        ground = min(v.co.z for v in mesh.data.vertices)
        for vertex in mesh.data.vertices:
            vertex.co.z -= ground
        mesh.data.update()
        rig = self.rig(mesh, ground) if self.spec["rigged"] or (
            kind == "humanoid" and self.spec["pose"] in {"stride", "ready"}) else None
        if rig and not self.spec["rigged"]:
            bpy.context.view_layer.objects.active = mesh
            bpy.ops.object.modifier_apply(modifier="Деформация")
            mesh.parent = None
            bpy.data.objects.remove(rig, do_unlink=True)
            rig = None
        return mesh, rig

    def rig(self, mesh, ground):
        data = bpy.data.armatures.new("Скелет")
        rig = bpy.data.objects.new("Скелет", data)
        bpy.context.collection.objects.link(rig)
        rig.show_in_front = True
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        for name, (head, tail, parent) in self.bones.items():
            bone = data.edit_bones.new(name)
            bone.head = Vector(head) * self.scale - Vector((0, 0, ground))
            bone.tail = Vector(tail) * self.scale - Vector((0, 0, ground))
            if parent:
                bone.parent = data.edit_bones[parent]
        bpy.ops.object.mode_set(mode="OBJECT")
        mesh.parent = rig
        modifier = mesh.modifiers.new("Деформация", "ARMATURE")
        modifier.object = rig
        modifier.use_deform_preserve_volume = True
        keys = {"forearm.L": .71, "forearm.R": -.47, "thigh.L": -.27, "thigh.R": .16,
                "shin.L": .37, "shin.R": .30, "upper_arm.L": .20, "upper_arm.R": -.11}
        baseline = {"stride": .38, "ready": .62}.get(self.spec["pose"], 0)
        for name, angle in keys.items():
            bone = rig.pose.bones[name]
            bone.rotation_mode = "XYZ"
            bone.rotation_euler.x = angle * baseline
            if self.spec["rigged"]:
                for frame, weight in ((1, baseline), (16, 1), (32, baseline)):
                    bone.rotation_euler.x = angle * weight
                    bone.keyframe_insert("rotation_euler", frame=frame, group=name)
        if self.spec["rigged"]:
            rig.animation_data.action.name = "Сгибание рук и ног"
        return rig


def mesh_metrics(mesh):
    data = mesh.data
    data.calc_loop_triangles()
    if not data.loop_triangles or any(not all(map(math.isfinite, v.co)) for v in data.vertices):
        raise ValueError("Пустая сетка или неконечные координаты")
    if any(triangle.area <= 1e-13 for triangle in data.loop_triangles):
        raise ValueError("Сетка содержит вырожденные треугольники")
    return len(data.loop_triangles)


def camera(scene, mesh):
    camera_data = bpy.data.cameras.new("Студийная камера")
    camera_object = bpy.data.objects.new("Студийная камера", camera_data)
    scene.collection.objects.link(camera_object)
    scene.camera = camera_object
    scene.render.engine = "BLENDER_WORKBENCH"
    shade = scene.display.shading
    shade.light = "STUDIO"
    shade.color_type = "MATERIAL"
    shade.show_shadows = True
    shade.show_cavity = True
    shade.cavity_type = "BOTH"
    shade.background_type = "WORLD"
    scene.world.color = (.083, .083, .083)
    scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = 640, 640, 100
    scene.render.image_settings.file_format = "PNG"
    scene.view_settings.view_transform = "Standard"
    camera_data.type = "ORTHO"
    corners = [mesh.matrix_world @ Vector(c) for c in mesh.bound_box]
    center = sum(corners, Vector((0, 0, 0))) / 8
    radius = max((p-center).length for p in corners)
    camera_data.ortho_scale = radius * 2.12
    camera_data.clip_start = max(.001, radius*.004)
    camera_data.clip_end = max(10, radius*15)

    def orient(direction):
        camera_object.location = center + Vector(direction).normalized() * radius * 3.7
        camera_object.rotation_euler = (center - camera_object.location).to_track_quat("-Z", "Y").to_euler()

    return orient


def render(scene, filename):
    scene.render.filepath = "/work/" + filename
    bpy.ops.render.render(write_still=True)


def check_export(rigged):
    fps = bpy.context.scene.render.fps
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.render.fps = fps
    bpy.ops.import_scene.gltf(filepath="/work/model.glb")
    scene = bpy.context.scene
    arms = [o for o in scene.objects if o.type == "ARMATURE"]
    custom_shapes = {bone.custom_shape for arm in arms for bone in arm.pose.bones if bone.custom_shape}
    meshes = [o for o in scene.objects if o.type == "MESH" and o not in custom_shapes]
    if not meshes or not any(o.data.materials for o in meshes):
        raise ValueError("Импорт GLB потерял сетку или материалы")
    imported = sum(map(mesh_metrics, meshes))
    if not rigged:
        return {"meshes": len(meshes), "triangles": imported, "bones": 0, "animated": False}
    if len(arms) != 1 or len(arms[0].data.bones) < 10 or not arms[0].animation_data:
        raise ValueError("Импорт GLB не сохранил скелет и анимацию")
    if any(not v.groups or abs(sum(g.weight for g in v.groups)-1) > 0.015
           for obj in meshes for v in obj.data.vertices):
        raise ValueError("Импорт GLB потерял веса")

    def pose(frame):
        scene.frame_set(frame)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        return [obj.matrix_world @ v.co for mesh in meshes for obj in [mesh.evaluated_get(depsgraph)]
                for v in obj.data.vertices]

    first, second = pose(1), pose(16)
    changed = sum((a-b).length > .003 for a, b in zip(first, second, strict=True))
    if changed < 50:
        raise ValueError("Скиннинг импортированной сетки не реагирует на анимацию")
    return {"meshes": len(meshes), "triangles": imported, "bones": len(arms[0].data.bones),
            "animated": True, "deformed_vertices": changed}


def build():
    data = json.loads(Path("/work/spec.json").read_text(encoding="utf-8"))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.world = bpy.data.worlds.new("Студия")
    scene.unit_settings.system = "METRIC"
    scene.render.fps = 24
    scene.frame_start, scene.frame_end = 1, 32
    mesh, rig = Builder(data["spec"]).assemble()
    bpy.context.view_layer.update()
    scene.frame_set(1)
    metrics = {"triangles": mesh_metrics(mesh), "meshes": 1, "dimensions_m": list(mesh.dimensions),
               "materials": [m.name for m in mesh.data.materials], "rigged": data["spec"]["rigged"]}
    orient = camera(scene, mesh)
    if data["spec"].get("white_background"):
        scene.world.color = (1, 1, 1)
    orient((1.15, -2.45, .92))
    bpy.ops.object.select_all(action="DESELECT")
    mesh.select_set(True)
    if rig:
        rig.select_set(True)
    bpy.context.view_layer.objects.active = mesh
    bpy.ops.wm.save_as_mainfile(filepath="/work/model.blend", compress=True)
    bpy.ops.export_scene.gltf(filepath="/work/model.glb", export_format="GLB", use_selection=True,
                              export_animations=data["spec"]["rigged"], export_apply=False)
    render(scene, "preview.png")
    orient((0, -1, .02))
    render(scene, "front.png")
    orient((1, 0, .03))
    render(scene, "side.png")
    # F3.1: вид сзади нужен набору качества; обычный прогон панели его не запрашивает.
    if "back" in (data.get("views") or ()):
        orient((0, 1, .02))
        render(scene, "back.png")
    if data["spec"]["rigged"]:
        scene.frame_set(16)
        orient((1.25, -2.45, .7))
        render(scene, "pose.png")
    metrics["roundtrip"] = check_export(data["spec"]["rigged"])
    Path("/work/scene-report.json").write_text(json.dumps(data | metrics, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    build()
