"""Строит шесть видов контрольной сцены внутри Blender без сети."""

import json
import sys
from pathlib import Path

sys.path.insert(0, "/work")
import blender_kit as kit

root = Path("/work")
data = json.loads((root / "spec.json").read_text())
defect = data["defect"]
sheet = data["spec"]
if defect == "wrong_pose":
    sheet["pose"] = "T" if sheet["pose"] == "A" else "A"
elif defect == "doll":
    sheet.update(hair=None, headwear=None)
    kit.eyes = kit.facial_features = lambda parts: None
elif defect == "floating":
    original_grip = kit.Parts.grip

    def displaced_grip(self, *args, **kwargs):
        return original_grip(self, *args, **kwargs) + kit.Vector((self.h * .32, 0, .08))

    kit.Parts.grip = displaced_grip
elif defect == "clipping":
    original_part = kit.build_part

    def clipped(parts, spec, **kwargs):
        start = len(parts.objects)
        row = original_part(parts, spec, **kwargs)
        if spec["id"] in {"tunic", "jacket", "chest_armor"}:
            for obj in parts.objects[start:]:
                for vertex in obj.data.vertices:
                    vertex.co.y *= .52
        return row

    kit.build_part = clipped

original_render = kit.render


class ViewsComplete(Exception):
    pass


def capture(scene, name):
    if name != "left.png":
        original_render(scene, name)
    if name == "hands.png":
        raise ViewsComplete


kit.render = capture
try:
    kit.build_character(sheet)
except ViewsComplete:
    pass
