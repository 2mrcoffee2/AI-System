"""H.4: хост-обёртка доводки сетки персонажа — без Docker, на записанных отчётах
(tests/data/character_finish) и подставном исполнителе. Честно: записанные отчёты
получены на процедурных сетках agentos/blender_asset.py, не на реальном выводе
image-to-3D (см. docs/HANDOFF.md); боевой прогон в Docker — tests/test_character_finish_live.py.
"""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from agentos.studios.scene.character_finish_tools import (
    ASSET_IMAGE,
    CharacterFinishTools,
    FinishSpec,
    finish_quality_summary,
)
from agentos.tools.base import ToolError
from agentos.tools.sandbox import DockerExecutor, ExecResult
from agentos.tools.workspace import Workspace

DATA = Path(__file__).parent / "data" / "character_finish"


def report(name: str) -> dict:
    return json.loads((DATA / f"{name}.report.json").read_text(encoding="utf-8"))


def test_recorded_reports_show_cleanup_and_decimation():
    clean = report("character_clean")
    assert clean["before"]["shells"] > clean["after"]["shells"]
    assert clean["after"]["triangles"] <= 1500
    assert clean["after"]["watertight"]
    assert clean["removed_small_shells"] > 0
    assert clean["rig_quality"]["status"] == "ok"


def test_recorded_noisy_report_still_cleans_up_despite_extra_shell_and_noise():
    """H.4: та же доводка на «зашумлённой» сетке (subdivide + шум + лишняя оболочка)."""
    noisy = report("character_noisy")
    assert noisy["before"]["shells"] > noisy["after"]["shells"]
    assert noisy["after"]["triangles"] <= 1500
    assert noisy["removed_small_shells"] >= noisy["before"]["shells"] - noisy["after"]["shells"]


def test_requires_assets_image_without_network(tmp_path):
    ws = Workspace(tmp_path)
    with pytest.raises(ToolError, match="agentos-sandbox:3d-assets"):
        CharacterFinishTools(ws, DockerExecutor(ws, "agentos-sandbox:3d"))
    with pytest.raises(ToolError, match="agentos-sandbox:3d-assets"):
        CharacterFinishTools(ws, DockerExecutor(ws, ASSET_IMAGE, allow_network=True))


def test_finish_rejects_missing_or_unsupported_input(tmp_path):
    ws = Workspace(tmp_path)
    tool = CharacterFinishTools(ws, DockerExecutor(ws, ASSET_IMAGE))
    with pytest.raises(ToolError, match="GLB/GLTF/OBJ/PLY"):
        tool.finish(FinishSpec(input="model.glb"))
    (ws.root / "model.txt").write_text("not a mesh", encoding="utf-8")
    with pytest.raises(ToolError, match="GLB/GLTF/OBJ/PLY"):
        tool.finish(FinishSpec(input="model.txt"))


def test_finish_reports_blender_failure(tmp_path):
    ws = Workspace(tmp_path)
    (ws.root / "model.glb").write_bytes(b"not a real glb")

    class Recorder(DockerExecutor):
        def run(self, command, timeout_s):
            assert "character_finish.py" in command
            return ExecResult(exit_code=1, stdout="", stderr="RuntimeError: bad glb", timed_out=False)

    tool = CharacterFinishTools(ws, Recorder(ws, ASSET_IMAGE))
    with pytest.raises(ToolError, match="RuntimeError"):
        tool.finish(FinishSpec(input="model.glb"))


def test_finish_reports_timeout(tmp_path):
    ws = Workspace(tmp_path)
    (ws.root / "model.glb").write_bytes(b"glb")

    class SlowRecorder(DockerExecutor):
        def run(self, command, timeout_s):
            return ExecResult(exit_code=-9, stdout="", stderr="", timed_out=True)

    tool = CharacterFinishTools(ws, SlowRecorder(ws, ASSET_IMAGE))
    with pytest.raises(ToolError, match="180 с"):
        tool.finish(FinishSpec(input="model.glb"))


def test_finish_requires_output_files(tmp_path):
    ws = Workspace(tmp_path)
    (ws.root / "model.glb").write_bytes(b"glb")

    class MissingOutput(DockerExecutor):
        def run(self, command, timeout_s):
            (self.ws.root / "finish-report.json").write_text(
                '{"before": {}, "after": {}, "removed_small_shells": 0, "rig_quality": null}',
                encoding="utf-8")
            return ExecResult(exit_code=0, stdout="", stderr="", timed_out=False)

    tool = CharacterFinishTools(ws, MissingOutput(ws, ASSET_IMAGE))
    with pytest.raises(ToolError, match="finished.glb"):
        tool.finish(FinishSpec(input="model.glb"))


def test_finish_quality_summary_reads_before_after_and_rig():
    summary = finish_quality_summary(report("character_clean"))
    assert "Треугольники" in summary and "Риггинг: ok" in summary


def test_finish_spec_rejects_invalid_values():
    with pytest.raises(ValidationError):
        FinishSpec(input="model.glb", target_triangles=0)
    with pytest.raises(ValidationError):
        FinishSpec(input="model.glb", height_m=-1)
