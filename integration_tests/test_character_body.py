"""Измерения сетки и скелета в Blender."""

import json
from pathlib import Path

import pytest

from agentos.character_sheet import Body
from agentos.scene_tools import ASSET_IMAGE
from agentos.tools.sandbox import DockerExecutor
from agentos.tools.workspace import Workspace

pytestmark = pytest.mark.docker
SCRIPTS = Path(__file__).parents[1] / "agentos"


@pytest.mark.parametrize(("pose", "body"), [
    ("A", Body()),
    ("T", Body(style="mid", build="stocky", height_m=2.1)),
    ("A", Body(style="low", chibi=True, build="slim", height_m=1.15)),
    ("A", Body(style="mid", chibi=True, head_scale=1.23, limb_scale=.83)),
    ("T", Body(style="low", chibi=True, head_scale=.88, limb_scale=1.17)),
])
def test_body_geometry(tmp_path, pose, body):
    workspace = Workspace(tmp_path)
    for script in ("character_body.py", "character_finish.py"):
        (tmp_path / script).write_bytes((SCRIPTS / script).read_bytes())
    spec = {"body": body.model_dump(), "pose": pose}
    (tmp_path / "body.json").write_text(json.dumps(spec), encoding="utf-8")
    result = DockerExecutor(workspace, ASSET_IMAGE).run(
        "PYTHONPATH=/work blender --background --threads 2 --python-use-system-env --python-exit-code 1 --python /work/character_body.py", 90,
    )
    assert result.exit_code == 0, result.format(90)
    report = json.loads((tmp_path / "body-report.json").read_text())
    assert report["valid"], report
    rig = report["rig_quality"]
    assert 0 <= rig["suspicious_vertices"] <= 2 * rig["suspicious_edges"]
    assert report["bones"] == 21 and report["max_influences"] <= 4 and report["weight_error"] < 1e-6
