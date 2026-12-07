"""Эталонные сетки для тестов доводки персонажа (H.4): строятся в agentos-sandbox:3d-assets,
без сети. Честно: обе сетки процедурные (agentos/blender_asset.py), не реальный вывод
image-to-3D — доводка на настоящих выводах моделей не проверялась (см. docs/HANDOFF.md).

  character_clean.glb  — процедурный гуманоид blender_asset.py, без доработки.
  character_noisy.glb  — та же сетка с subdivide, шумом по вершинам и лишней мелкой
                         оболочкой — имитация сырого вывода image-to-3D.

Запуск (нужен Docker и образ agentos-sandbox:3d-assets): python scripts/make_character_finish_fixtures.py
"""

from __future__ import annotations

import json
import shlex
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agentos.studios.scene.scene_asset import ASSET_SCRIPT
from agentos.tools import DockerExecutor, Workspace

SPEC = {
    "spec": {
        "name": "Character", "kind": "humanoid", "primary": "#4B3621", "secondary": "#2E7D32",
        "accent": "#1B5E20", "face": "#C8A27A", "height_m": 1.8, "build": "balanced",
        "head_size": 1.0, "limb_length": 1.0, "style": "rounded", "pose": "neutral",
        "outfit": "plain", "mask": False, "boots": False, "backpack": False, "antennae": 0,
        "ears": "round", "tail": "none", "horns": False, "rigged": False,
    },
    "views": [],
}

NOISE_SCRIPT = """
import bpy, bmesh, random
random.seed(7)
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath="/work/model.glb")
obj = [o for o in bpy.context.scene.objects if o.type == "MESH"][0]
bpy.context.view_layer.objects.active = obj
obj.select_set(True)
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.mesh.subdivide(number_cuts=1)
bpy.ops.object.mode_set(mode="OBJECT")
for v in obj.data.vertices:
    v.co.x += random.uniform(-0.004, 0.004)
    v.co.y += random.uniform(-0.004, 0.004)
    v.co.z += random.uniform(-0.004, 0.004)
obj.data.update()
bpy.ops.mesh.primitive_cube_add(size=0.02, location=(0.4, 0.9, 1.9))
bpy.context.object.name = "Мусорный кусок"
bpy.ops.object.select_all(action="DESELECT")
obj.select_set(True)
bpy.context.object.select_set(True)
bpy.context.view_layer.objects.active = obj
bpy.ops.export_scene.gltf(filepath="/work/noisy.glb", export_format="GLB", use_selection=False)
"""


def main() -> int:
    target = ROOT / "tests" / "data" / "character_finish"
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="agentos-character-") as directory:
        ws = Workspace(directory)
        executor = DockerExecutor(ws, "agentos-sandbox:3d-assets")
        with ws.open_file("build-asset.py", "w") as stream:
            stream.write(ASSET_SCRIPT)
        with ws.open_file("spec.json", "w") as stream:
            stream.write(json.dumps(SPEC))
        result = executor.run(shlex.join(["blender", "--background", "--factory-startup",
                                          "--python-exit-code", "1", "--python", "/work/build-asset.py"]), 180)
        if result.exit_code:
            print(result.format(180))
            return 1
        (target / "character_clean.glb").write_bytes((Path(directory) / "model.glb").read_bytes())
        result = executor.run(shlex.join(["blender", "--background", "--factory-startup",
                                          "--python-exit-code", "1", "--python-expr", NOISE_SCRIPT]), 120)
        if result.exit_code:
            print(result.format(120))
            return 1
        (target / "character_noisy.glb").write_bytes((Path(directory) / "noisy.glb").read_bytes())
    for name in ("character_clean.glb", "character_noisy.glb"):
        print(name, (target / name).stat().st_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
