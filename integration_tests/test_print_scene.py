"""Эталонные STL и читаемая структура 3MF."""

import xml.etree.ElementTree as ET
from pathlib import Path
from shutil import copyfile
from zipfile import ZipFile

import pytest

from agentos.core.config import PrintCfg, SandboxCfg
from agentos.studios.scene.print_scene import inspect_print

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


def test_printer_profile_reaches_docker_analyzer(tmp_path):
    from agentos.core.config import PrintProfile

    copyfile(DATA / "oversize-print-box.stl", tmp_path / "sample.stl")
    result = inspect_print(tmp_path, "sample.stl", SandboxCfg(), PrintCfg(profile=PrintProfile()))
    assert result["print"]["checks"]["volume"]
    assert result["print"]["settings"]["volume_mm"] == [220, 220, 250]
    assert result["print"]["settings"]["nozzle_mm"] == .4


def test_thin_area_and_local_repair(tmp_path):
    from agentos.core.config import PrintProfile

    copyfile(DATA / "thin-print-plate.stl", tmp_path / "sample.stl")
    before = (tmp_path / "sample.stl").read_bytes()
    cfg = PrintCfg(profile=PrintProfile())
    result = inspect_print(tmp_path, "sample.stl", SandboxCfg(), cfg, repair=True)
    assert (tmp_path / "sample.stl").read_bytes() == before
    repair = result["print"]["repair"]
    assert repair["status"] == "accepted", repair
    assert repair["before_percent"] > 3 and repair["after_percent"] < repair["before_percent"]
    assert result["watertight"] and (tmp_path / "thickened.stl").is_file()


def test_base_guard_rejects_shift_but_accepts_original(tmp_path):
    from agentos.resources import SCRIPTS_DIR
    from agentos.studios.scene.scene_tools import ASSET_IMAGE
    from agentos.tools.sandbox import DockerExecutor
    from agentos.tools.workspace import Workspace

    for name in ("repair_thin_mesh.py", "hollow_figurine.py"):
        copyfile(SCRIPTS_DIR / name, tmp_path / name)
    copyfile(DATA / "thin-print-plate.stl", tmp_path / "input.stl")
    result = DockerExecutor(Workspace(tmp_path), ASSET_IMAGE).run(
        """python - <<'PY'
import trimesh
from repair_thin_mesh import protect_base
protect_base("input.stl", "input.stl")
mesh = trimesh.load("input.stl")
mesh.apply_translation((0, 0, .1))
mesh.export("shifted.stl")
try:
    protect_base("input.stl", "shifted.stl")
except ValueError as error:
    assert "нижняя плоскость" in str(error)
else:
    raise AssertionError("Пропущен сдвиг основания")
PY""", 60)
    assert result.exit_code == 0, result.format(60)
