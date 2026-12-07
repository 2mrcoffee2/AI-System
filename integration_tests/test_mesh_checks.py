"""T19.11 вживую: анализ эталонных сеток в agentos-sandbox:3d совпадает с записанными отчётами."""

import json
import shutil
from pathlib import Path

import pytest

from agentos.studios.scene.scene_tools import InspectMeshArgs, SceneTools
from agentos.tools import DockerExecutor, Workspace

pytestmark = pytest.mark.docker
MESHES = Path(__file__).parents[1] / "tests" / "data" / "meshes"


@pytest.mark.parametrize("name", ["plate_two_holes", "blind_hole", "hollow_box", "plate_inverted", "plate_open"])
def test_reference_mesh_report(tmp_path, name):
    shutil.copy(MESHES / f"{name}.stl", tmp_path / "part.stl")
    ws = Workspace(tmp_path)
    data = json.loads(SceneTools(ws, DockerExecutor(ws, "agentos-sandbox:3d")).inspect(InspectMeshArgs(path="part.stl")))
    expected = json.loads((MESHES / f"{name}.report.json").read_text(encoding="utf-8"))
    assert data == expected
