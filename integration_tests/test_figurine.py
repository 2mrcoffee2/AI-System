"""Слияние реального вывода CharacterSheet, STL и 3MF в контейнерах."""

from shutil import copyfile

import pytest

from agentos.core.config import PrintCfg, SandboxCfg
from agentos.studios.scene.character_kit import prepare_kit, render_kit
from agentos.studios.scene.figurine import (
    FIGURINE_FILES,
    FigurineSettings,
    prepare_figurine,
)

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


def test_hollow_mid_poly_druid_keeps_drain_and_one_surface(tmp_path):
    def stage(*_args):
        pass

    prompt = ("Stylized 3D character model of a forest druid in a leafy cloak and simple leather tunic, "
              "standing in an A-pose, full body, mid-poly game character, chunky stylized leaves, "
              "smooth unified mesh, simple pouch on belt, no small twigs or grass details, "
              "isolated on plain white background.")
    data = prepare_kit(prompt, [], None, None, stage)
    data["spec"]["seed"] = 1105453107
    data["spec"]["cloak"]["leaf_count"] = 44
    ws, _ = render_kit(tmp_path / "kit", SandboxCfg(), stage, data)
    work = tmp_path / "print"
    work.mkdir()
    copyfile(ws.resolve("model.glb"), work / "model.glb")
    result = prepare_figurine(work, "model.glb", SandboxCfg(), PrintCfg(),
                              FigurineSettings(height_mm=60, hollow_wall_mm=1.2))
    cavity = result["figurine"]["hollow"]
    assert result["shells"] == 1 and result["watertight"] and result["normals"] == "outward"
    details = result["figurine"]
    assert 12 <= len(details["orientation"]["candidates"]) <= 24
    assert details["reasons"] and details["readiness"] in {"готово", "готово с поддержками", "не готово"}
    assert any(r.get("wall_samples") for r in details["orientation"]["regions"].values())
    assert result["faces"] <= 60000 or not details["budget"]["accepted"]
    assert result["print"]["input_orientation"]["flat_base"]
    assert cavity["drain_mm"] >= 1.3 and cavity["hollow_volume_mm3"] < cavity["solid_volume_mm3"] * .9
    assert result["wall"]["p05_mm"] >= 1.0
    assert all((work / name).stat().st_size > 0 for name in FIGURINE_FILES)


def test_hollow_roundtrip_3mf_matches_stl(tmp_path, input_kit):
    """Обе сериализации сохраняют треугольники полой фигурки другого размера."""
    import struct
    import xml.etree.ElementTree as ET
    from zipfile import ZipFile

    copyfile(input_kit, tmp_path / "model.glb")
    report = prepare_figurine(tmp_path, "model.glb", SandboxCfg(), PrintCfg(),
                              FigurineSettings(height_mm=58, hollow_wall_mm=1.3))
    assert report["watertight"] and report["shells"] == 1 and report["normals"] == "outward"
    with (tmp_path / "figurine.stl").open("rb") as stream:
        stream.seek(80)
        triangles, = struct.unpack("<I", stream.read(4))
    with ZipFile(tmp_path / "figurine.3mf") as archive:
        model = ET.fromstring(archive.read("3D/3dmodel.model"))
    assert model.get("unit") == "millimeter" and len(model.findall(".//{*}triangle")) == triangles
