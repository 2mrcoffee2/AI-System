"""Слияние реального вывода CharacterSheet, STL и 3MF в контейнерах."""

from shutil import copyfile

import pytest

from agentos.character_kit import prepare_kit, render_kit
from agentos.config import PrintCfg, SandboxCfg
from agentos.figurine import FIGURINE_FILES, FigurineSettings, prepare_figurine

pytestmark = pytest.mark.docker


@pytest.fixture(scope="module")
def input_kit(tmp_path_factory):
    work = tmp_path_factory.mktemp("figurine-kit")
    def stage(*args):
        pass

    data = prepare_kit("Druid in a leafy cloak, leather tunic and boots, belt pouch, A-pose", [], None, None, stage)
    ws, report = render_kit(work, SandboxCfg(), stage, data)
    assert report["validity"]["status"] == "passed"
    return ws.resolve("model.glb")


@pytest.mark.parametrize("wall", [None, 1.2])
def test_druid_figurine(tmp_path, input_kit, wall):
    copyfile(input_kit, tmp_path / "model.glb")
    result = prepare_figurine(tmp_path, "model.glb", SandboxCfg(), PrintCfg(),
                              FigurineSettings(height_mm=60, hollow_wall_mm=wall))
    assert result["watertight"] and result["shells"] == 1
    assert result["extents"][2] == pytest.approx(60, abs=.6)
    assert result["print"]["input_orientation"]["flat_base"] and result["wall"]["samples"] > 0
    assert all((tmp_path / name).stat().st_size > 0 for name in FIGURINE_FILES)
    if wall is not None:
        cavity = result["figurine"]["hollow"]
        assert cavity["hollow_volume_mm3"] < cavity["solid_volume_mm3"]
        assert cavity["drain_mm"] > 1
