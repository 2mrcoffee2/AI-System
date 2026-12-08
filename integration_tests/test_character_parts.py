"""Генерация всех записей каталога и проверка весов в Blender."""

import json

import pytest

from agentos.resources import SCRIPTS_DIR as SCRIPTS
from agentos.studios.scene.character_sheet import PART_IDS, CharacterSheet, Cloak, Part
from agentos.studios.scene.scene_tools import ASSET_IMAGE
from agentos.tools.sandbox import DockerExecutor
from agentos.tools.workspace import Workspace

pytestmark = pytest.mark.docker

CHECK = """
import bpy
import json
from pathlib import Path
from character_body import build_body
from character_parts import CATALOG, Parts, build_part
data = json.loads(Path("/work/test.json").read_text())
bpy.ops.wm.read_factory_settings(use_empty=True)
obj, rig, marks, metrics = build_body(data["sheet"]["body"], data["sheet"]["pose"])
parts = Parts(obj, marks, data["sheet"])
reports = []
for p in data["parts"]:
    start = len(parts.objects)
    reports.append(build_part(parts, p))
    for piece in parts.objects[start:]:
        assert piece.data.vertices, p
        assert all(0 < len(v.groups) <= 4 for v in piece.data.vertices), (p, piece.name)
assert set(CATALOG) - {"cloak_leaves"} == {r["id"] for r in reports}
Path("/work/result.json").write_text(json.dumps(reports))
"""


@pytest.mark.parametrize(("style", "pose"), [("mid", "A"), ("low", "T")])
def test_catalog(tmp_path, style, pose):
    workspace = Workspace(tmp_path)
    for script in ("character_body.py", "character_finish.py", "character_parts.py"):
        (tmp_path / script).write_bytes((SCRIPTS / script).read_bytes())
    identifiers = sorted({part for slot in PART_IDS.values() for part in slot})
    parts = [Cloak(id=identifier, leaves=True) if identifier.startswith("cloak_") else Part(id=identifier)
             for identifier in identifiers]
    sheet = CharacterSheet(body={"style": style}, pose=pose)
    (tmp_path / "test.json").write_text(json.dumps({
        "sheet": sheet.model_dump(), "parts": [part.model_dump() for part in parts],
    }))
    (tmp_path / "test.py").write_text(CHECK)
    result = DockerExecutor(workspace, ASSET_IMAGE).run(
        "PYTHONPATH=/work blender --background --threads 2 --python-use-system-env --python-exit-code 1 "
        "--python /work/test.py", 90,
    )
    assert result.exit_code == 0, result.format(90)
    reports = json.loads((tmp_path / "result.json").read_text())
    assert len(reports) >= 25
    assert not [row for row in reports if not row["budget_ok"]], reports
    assert all(row["license"] and row["material"] for row in reports)
