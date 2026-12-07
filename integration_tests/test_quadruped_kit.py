"""Сборка общего графа четвероногих и повторный импорт GLB."""

import pytest

from agentos.core.config import SandboxCfg
from agentos.studios.scene.character_kit import prepare_kit, render_kit

pytestmark = pytest.mark.docker


@pytest.mark.parametrize(("preset", "style"), [("fox", "low"), ("wolf", "mid"), ("cat", "low"), ("horse", "mid")])
def test_creature_geometry(tmp_path, preset, style):
    stage = lambda *_: None
    request = prepare_kit(f"{preset} with saddle, {style}-poly", [], None, None, stage)
    assert request["spec"]["creature"] == preset
    _, result = render_kit(tmp_path, SandboxCfg(), stage, request)
    assert result["body"]["shells"] == 1 and result["body"]["watertight"], result["body"]
    assert result["body"]["symmetry_error"] < .02
    assert result["roundtrip"]["animated"] and result["roundtrip"]["bones"] == 16
    assert result["rig_quality"]["status"] == "ok", result["rig_quality"]
    assert result["validity"]["status"] == "passed", result["validity"]
