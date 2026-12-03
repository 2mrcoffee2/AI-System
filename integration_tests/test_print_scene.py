"""Эталонные STL и читаемая структура 3MF."""

import xml.etree.ElementTree as ET
from pathlib import Path
from shutil import copyfile
from zipfile import ZipFile

import pytest

from agentos.config import PrintCfg, SandboxCfg
from agentos.print_scene import inspect_print

pytestmark = pytest.mark.docker
DATA = Path(__file__).parents[1] / "tests" / "data" / "meshes"


@pytest.mark.parametrize("name", ["thin-print-plate", "oversize-print-box", "overhang-print-wedge", "plate_open"])
def test_analyzer_fixtures(tmp_path, name):
    copyfile(DATA / (name + ".stl"), tmp_path / "sample.stl")
    result = inspect_print(tmp_path, "sample.stl", SandboxCfg(), PrintCfg())
    printed = result["print"]
    checks = printed["checks"]
    if name == "plate_open":
        assert not checks["watertight"] and result["3mf"] is None
        return
    assert checks["watertight"] and checks["outward_normals"]
    if name == "thin-print-plate":
        assert not checks["detail"] and not checks["wall"]
        assert .54 <= printed["minimum_detail"]["estimated_mm"] <= .56
    elif name == "oversize-print-box":
        assert not checks["volume"] and not any(item["fits_volume"] for item in printed["candidates"])
    else:
        assert printed["input_orientation"]["overhang_mm2"] > 0
        assert printed["recommended_orientation"]["flat_base"]
        assert printed["recommended_orientation"]["overhang_mm2"] == 0
    with ZipFile(tmp_path / result["3mf"]) as archive:
        assert archive.testzip() is None
        document = ET.fromstring(archive.read("3D/3dmodel.model"))
        assert document.attrib["unit"] == "millimeter"
        assert len(document.findall(".//{*}triangle")) == result["faces"]
