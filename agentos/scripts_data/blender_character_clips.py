"""Собственные циклические клипы для скелета гуманоида. Исполняется в Blender."""

import math

import bpy
from mathutils import Matrix, Quaternion, Vector

CLIP_SECONDS = {"Idle": 2., "Walk": 1., "Run": .7, "Wave": 2.}


def rotations(name, phase):
    swing = math.sin(phase)
    lift = .5 - .5 * math.cos(phase)
    if name == "Idle":
        return {"Chest": ("X", .075 * lift), "Neck": ("X", -.035 * lift)}
    if name == "Wave":
        return {"UpperArm.L": ("Y", -1.85 * lift),
                "LowerArm.L": ("Y", (-.52 + .30 * math.sin(phase * 4)) * lift)}
    stride = .54 if name == "Walk" else .85
    pose = {}
    for side, sign in (("L", 1), ("R", -1)):
        knee = .95 * max(0, -sign * swing) * stride
        pose["UpperLeg." + side] = ("X", sign * swing * stride)
        pose["LowerLeg." + side] = ("X", knee)
        pose["Foot." + side] = ("X", -sign * swing * stride - knee)
        pose["UpperArm." + side] = ("X", -sign * swing * stride * .6)
    return pose


def bake_clips(rig, scene):
    demo = rig.animation_data.action
    rig.animation_data_clear()
    if demo and not demo.users:
        bpy.data.actions.remove(demo)
    for bone in rig.pose.bones:
        bone.matrix_basis = Matrix.Identity(4)
        bone.rotation_mode = "QUATERNION"
    animation = rig.animation_data_create()
    scene.render.fps = 30
    scene.frame_end = 61
    for name, seconds in CLIP_SECONDS.items():
        action = bpy.data.actions.new(name)
        animation.action = action
        steps = round(seconds * scene.render.fps)
        for frame in range(steps + 1):
            for bone_name, (axis, angle) in rotations(name, math.tau * (frame % steps) / steps).items():
                bone = rig.pose.bones[bone_name]
                world_axis = Vector((1, 0, 0) if axis == "X" else (0, 1, 0))
                local_axis = bone.bone.matrix_local.to_quaternion().inverted() @ world_axis
                bone.rotation_quaternion = Quaternion(local_axis, angle)
                bone.keyframe_insert("rotation_quaternion", frame=frame + 1, group=bone_name)
        track = animation.nla_tracks.new()
        track.name = name
        track.strips.new(name, 1, action)
        track.mute = True
    animation.action = None
    scene.frame_set(1)
