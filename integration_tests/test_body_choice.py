"""Одинаковые требования к весам, кистям и импорту обеих основ."""

import json
import os

import pytest

from agentos.core.config import SandboxCfg
from agentos.studios.scene.cc0_body import cc0_available
from agentos.studios.scene.character_kit import prepare_kit, render_kit

pytestmark = pytest.mark.docker


@pytest.mark.parametrize(("preset", "style"), [(None, "mid"), ("male", "mid"), ("male", "low")])
def test_humanoid_body_sources(tmp_path, preset, style):
    if preset and not cc0_available(os.environ.get("AGENTOS_CC0_BODY_DIR")):
        pytest.skip("Нужны закреплённые CC0-файлы MakeHuman")

    def stage(*_args):
        pass

    data = prepare_kit("Mid-poly humanoid with tunic, visible fingers, A-pose", [], None, None, stage)
    data["spec"].update(cc0_preset=preset)
    data["spec"]["body"]["finger_rig"] = True
    data["spec"]["body"]["style"] = style
    ws, report = render_kit(tmp_path, SandboxCfg(), stage, data)
    origin = report["body_origin"]
    assert json.loads(ws.resolve("scene-manifest.json").read_text())["body_origin"] == origin
    assert origin["type"] == ("makehuman" if preset else "own")
    if preset:
        assert origin["license"] == "CC0 1.0" and origin["attribution"] and len(origin["version"]) == 40
    assert report["body"]["anatomy"]["fingers"] == {"L": 5, "R": 5}
    assert all(report["body"]["anatomy"]["face"].values())
    assert report["body"]["anatomy"]["detail_triangles"]["hands"] > 0
    if style == "low":
        assert 1500 <= report["triangles"] <= 4000
    assert report["body"]["max_influences"] <= 4 and report["body"]["weight_error"] < 1e-6
    assert report["body"]["checks"]["deformation"]
    assert report["roundtrip"]["bones"] == (41 if style == "mid" else 21)
    assert report["roundtrip"]["animated"] and report["validity"]["status"] == "passed"
    for imported in report["unity_readiness"]["formats"].values():
        assert set(imported["clips"]) == {"Idle", "Walk", "Run", "Wave"}
        assert all(clip["passed"] for clip in imported["clips"].values()), imported["reasons"]
