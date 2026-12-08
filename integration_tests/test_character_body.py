"""Измерения сетки и скелета в Blender."""

import json

import pytest

from agentos.resources import SCRIPTS_DIR as SCRIPTS
from agentos.studios.scene.character_sheet import Body
from agentos.studios.scene.scene_tools import ASSET_IMAGE
from agentos.tools.sandbox import DockerExecutor
from agentos.tools.workspace import Workspace

pytestmark = pytest.mark.docker


@pytest.mark.parametrize(("pose", "body"), [
    ("A", Body()),
    ("T", Body(style="mid", build="stocky", height_m=2.1)),
    ("A", Body(style="low", chibi=True, build="slim", height_m=1.15)),
    ("A", Body(style="mid", chibi=True, head_scale=1.23, limb_scale=.83)),
    ("T", Body(style="low", chibi=True, head_scale=.88, limb_scale=1.17)),
    ("A", Body(species="elf", style="mid")),
    ("A", Body(species="dwarf")),
    ("A", Body(species="orc", style="mid")),
    ("A", Body(species="child")),
    ("T", Body(species="chibi", style="mid")),
    ("A", Body(build="tall", height_m=2.1, style="mid")),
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
    lo, hi = (30, 45) if pose == "A" else (85, 95)
    assert all(lo <= angle <= hi for angle in report["upper_arm_degrees_from_vertical"])


def test_proportions_distinguish_dwarf_child_elf_and_heavy(tmp_path):
    ws = Workspace(tmp_path)
    for script in ("character_body.py", "character_finish.py"):
        (tmp_path / script).write_bytes((SCRIPTS / script).read_bytes())
    variants = {"human": Body(), "heavy": Body(build="heavy"), "female": Body(build="feminine"),
                "elf": Body(species="elf"), "dwarf": Body(species="dwarf"), "child": Body(species="child")}
    (tmp_path / "presets.json").write_text(json.dumps({name: body.model_dump() for name, body in variants.items()}))
    (tmp_path / "compare.py").write_text("""import json, sys
sys.path.insert(0, '/work')
from character_body import skeleton_layout
from pathlib import Path
values = {}
for name, body in json.loads(Path('/work/presets.json').read_text()).items():
    graph, _, _ = skeleton_layout(body, 'A')
    position = lambda link: graph[link][0]
    values[name] = (position('shoulderL').x * 2, position('hip').z, 1 - position('neck').z)
Path('/work/metrics.json').write_text(json.dumps(values))
""")
    result = DockerExecutor(ws, ASSET_IMAGE).run(
        "blender --background --threads 2 --python-exit-code 1 --python /work/compare.py", 30)
    assert result.exit_code == 0, result.format(30)
    values = json.loads((tmp_path / "metrics.json").read_text())
    assert values["heavy"][0] - values["elf"][0] >= .10
    assert values["elf"][1] - values["dwarf"][1] >= .12
    assert values["child"][2] - values["human"][2] >= .06
    assert abs(values["female"][0] - values["human"][0]) >= .03
