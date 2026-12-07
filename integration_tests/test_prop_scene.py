"""Проверки библиотеки и экспорта Blender в контейнере без сети."""

import json

import pytest

from agentos.core.config import SandboxCfg
from agentos.resources import SCRIPTS_DIR as SOURCE
from agentos.studios.scene.prop_scene import PROP_FILES, prepare_prop, render_prop
from agentos.studios.scene.prop_sheet import PROP_WORDS, PropSheet
from agentos.studios.scene.scene_tools import ASSET_IMAGE
from agentos.tools.sandbox import DockerExecutor
from agentos.tools.workspace import Workspace

pytestmark = pytest.mark.docker

CHECK = """
import bpy, json
from pathlib import Path
from blender_prop import prepare, inspect, decimate
specs = json.loads(Path("/work/specs.json").read_text())
rows = []
for spec in specs:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    obj, parts = prepare(spec)
    fine = inspect(obj)
    lod = inspect(decimate(obj, 2, .25))
    rows.append([spec["kind"], spec["variant"], fine, lod])
Path("/work/metrics.json").write_text(json.dumps(rows))
"""


def test_catalog_and_tree_variants(tmp_path):
    ws = Workspace(tmp_path)
    for name in ("prop_geometry.py", "blender_prop.py", "blender_asset.py"):
        (tmp_path / name).write_bytes((SOURCE / name).read_bytes())
    specs = [PropSheet(kind=kind).model_dump() for kind in PROP_WORDS]
    specs += [PropSheet(kind="tree", variant=variant, style="mid").model_dump() for variant in ("pine", "birch")]
    (tmp_path / "specs.json").write_text(json.dumps(specs))
    (tmp_path / "verify.py").write_text(CHECK)
    result = DockerExecutor(ws, ASSET_IMAGE).run(
        "PYTHONPATH=/work blender --background --threads 2 --python-use-system-env --python-exit-code 1 "
        "--python /work/verify.py", 120)
    assert result.exit_code == 0, result.format(120)
    rows = json.loads((tmp_path / "metrics.json").read_text())
    for kind, variant, fine, lod in rows:
        assert fine["closed"] and fine["normals"] and fine["uv"] and not fine["degenerate_triangles"], (
            kind, variant, fine)
        assert lod["uv"] and abs(lod["triangles"] / fine["triangles"] - .25) <= .085, (kind, variant, fine, lod)


def test_oak_export(tmp_path):
    data = prepare_prop("Oak tree with a thick gnarled trunk with exposed roots, lush canopy made of chunky "
                        "rounded foliage clusters", [], None, lambda *a: None, preset="unreal")
    ws, report = render_prop(tmp_path, SandboxCfg(), lambda *a: None, data)
    assert report["validity"]["status"] == "passed", report["validity"]
    assert all(report["game_import"][fmt]["passed"] for fmt in ("glb", "fbx"))
    assert report["export"]["fbx_up"] == "Z"
    assert {row["id"] for row in report["coverage"] if row["status"] == "built"} == {"trunk", "roots", "canopy"}
    assert all(ws.resolve(name).stat().st_size for name in PROP_FILES)
