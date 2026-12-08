"""R11.8: убедиться, что expression меняет геометрию рта независимо от того, видно ли это на рендере."""

import json

import pytest

from agentos.resources import SCRIPTS_DIR as SCRIPTS
from agentos.studios.scene.character_kit import KIT_SCRIPTS
from agentos.studios.scene.character_sheet import CharacterSheet
from agentos.studios.scene.scene_tools import ASSET_IMAGE
from agentos.tools.sandbox import DockerExecutor
from agentos.tools.workspace import Workspace

pytestmark = pytest.mark.docker

CHECK = """
import bpy
import json
from pathlib import Path
from character_body import build_body
from character_parts import Parts
from blender_kit import facial_features

data = json.loads(Path("/work/test.json").read_text())
results = {}
for label, expression in data["cases"]:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sheet = json.loads(json.dumps(data["sheet"]))
    sheet["body"]["expression"] = expression
    obj, rig, marks, metrics = build_body(sheet["body"], sheet["pose"])
    parts = Parts(obj, marks, sheet)
    facial_features(parts)
    mouth = [o for o in parts.objects if o.name.startswith("\\u0420\\u043e\\u0442")]
    assert mouth, "рот не построен"
    zs = [(o.matrix_world @ v.co).z for o in mouth for v in o.data.vertices]
    results[label] = {"min_z": min(zs), "max_z": max(zs), "vertex_count": len(zs)}
Path("/work/result.json").write_text(json.dumps(results))
"""


def test_smile_changes_mouth_geometry_even_when_hidden_by_beard(tmp_path):
    """Борода у дворфа закрывает рот на рендере (face.png/front.png не меняются),
    но улыбка должна реально менять геометрию рта — проверяем это по вершинам, не по пикселям."""
    workspace = Workspace(tmp_path)
    for script in (*KIT_SCRIPTS, "blender_kit.py"):
        (tmp_path / script).write_bytes((SCRIPTS / script).read_bytes())
    sheet = CharacterSheet(body={"species": "dwarf", "style": "low"}, pose="A")
    (tmp_path / "test.json").write_text(json.dumps({
        "sheet": sheet.model_dump(),
        "cases": [["neutral", "neutral"], ["smile", "smile"]],
    }))
    (tmp_path / "test.py").write_text(CHECK)
    result = DockerExecutor(workspace, ASSET_IMAGE).run(
        "PYTHONPATH=/work blender --background --threads 2 --python-use-system-env --python-exit-code 1 "
        "--python /work/test.py", 90,
    )
    assert result.exit_code == 0, result.format(90)
    geometry = json.loads((tmp_path / "result.json").read_text())
    assert geometry["neutral"]["vertex_count"] == geometry["smile"]["vertex_count"]
    assert geometry["smile"]["max_z"] > geometry["neutral"]["max_z"]
