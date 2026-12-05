"""Одинаковые требования к весам, кистям и импорту обеих основ."""

import json
import os

import pytest

from agentos.cc0_body import cc0_available
from agentos.character_kit import prepare_kit, render_kit
from agentos.config import SandboxCfg

pytestmark = pytest.mark.docker


@pytest.mark.parametrize("preset", [None, "male"])
def test_humanoid_body_sources(tmp_path, preset):
    if preset and not cc0_available(os.environ.get("AGENTOS_CC0_BODY_DIR")):
        pytest.skip("Нужны закреплённые CC0-файлы MakeHuman")

    def stage(*_args):
        pass

    data = prepare_kit("Mid-poly humanoid with tunic, visible fingers, A-pose", [], None, None, stage)
    data["spec"].update(cc0_preset=preset)
    data["spec"]["body"]["finger_rig"] = True
    ws, report = render_kit(tmp_path, SandboxCfg(), stage, data)
    origin = report["body_origin"]
    assert json.loads(ws.resolve("scene-manifest.json").read_text())["body_origin"] == origin
    assert origin["type"] == ("makehuman" if preset else "own")
    if preset:
        assert origin["license"] == "CC0 1.0" and origin["attribution"] and len(origin["version"]) == 40
    assert report["body"]["anatomy"]["fingers"] == {"L": 5, "R": 5}
    assert report["body"]["max_influences"] <= 4 and report["body"]["weight_error"] < 1e-6
    assert report["body"]["checks"]["deformation"] and report["roundtrip"]["bones"] == 51
    assert report["roundtrip"]["animated"] and report["validity"]["status"] == "passed"
