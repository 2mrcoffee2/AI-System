"""H.4 вживую: доводка сетки персонажа в agentos-sandbox:3d-assets совпадает с записанными
отчётами (tests/data/character_finish). Проверено только на процедурных сетках
agentos/blender_asset.py — чистой и «зашумлённой» (subdivide + шум + лишняя оболочка),
не на реальном выводе image-to-3D."""

import json
from pathlib import Path

import pytest

from agentos.studios.scene.character_finish_tools import (
    ASSET_IMAGE,
    CharacterFinishTools,
    FinishSpec,
)
from agentos.tools.sandbox import DockerExecutor
from agentos.tools.workspace import Workspace

pytestmark = pytest.mark.docker
DATA = Path(__file__).parents[1] / "tests" / "data" / "character_finish"


@pytest.mark.parametrize("name", ["character_clean", "character_noisy"])
def test_live_finish_matches_recorded_shape(tmp_path, name):
    recorded = json.loads((DATA / f"{name}.report.json").read_text(encoding="utf-8"))
    ws = Workspace(tmp_path)
    (ws.root / "model.glb").write_bytes((DATA / f"{name}.glb").read_bytes())
    tool = CharacterFinishTools(ws, DockerExecutor(ws, ASSET_IMAGE))
    report = tool.finish(FinishSpec(input="model.glb", target_triangles=1500, height_m=1.8, rig=True),
                         timeout_s=180)
    assert report["after"]["triangles"] <= 1500
    assert report["after"]["shells"] == recorded["after"]["shells"]
    assert report["removed_small_shells"] == recorded["removed_small_shells"]
    assert report["rig_quality"]["status"] == recorded["rig_quality"]["status"]
    assert (ws.root / "finished.glb").is_file() and (ws.root / "finished.blend").is_file()
