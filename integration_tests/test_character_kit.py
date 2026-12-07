"""Проверка настоящей сборки и экспорта конструктора."""

import json

import pytest

from agentos.core.config import SandboxCfg
from agentos.studios.scene.character_kit import KIT_FILES, prepare_kit, render_kit

pytestmark = pytest.mark.docker

DRUID = ("Stylized 3D character model of a forest druid in a leafy cloak and simple leather tunic, "
         "standing in an A-pose, full body, mid-poly game character, chunky stylized leaves, "
         "smooth unified mesh, simple pouch on belt, no small twigs or grass details, "
         "isolated on plain white background.")


def test_build_druid_and_export(tmp_path):
    def stage(*args):
        pass

    data = prepare_kit(DRUID, [], None, None, stage)
    workspace, report = render_kit(tmp_path, SandboxCfg(), stage, data)
    assert report["validity"]["status"] == "passed", report["validity"]
    assert report["quality"]["status"] == "not_assessed"
    assert report["roundtrip"]["bones"] == 21
    assert report["unity_readiness"]["passed"], report["unity_readiness"]["reasons"]
    assert set(report["unity_readiness"]["formats"]) == {"glb", "fbx"}
    for imported in report["unity_readiness"]["formats"].values():
        assert set(imported["clips"]) == {"Idle", "Walk", "Run", "Wave"}
        assert all(clip["passed"] for clip in imported["clips"].values())
    assert report["materials"] == ["AgentOS_Palette"]
    assert len(report["materials"]) <= 12
    assert not [row for row in report["coverage"] if row["status"] == "missing"]
    assert {row["id"] for row in report["parts"]} >= {"cloak_long", "cloak_leaves", "tunic", "belt_pouch"}
    assert all(workspace.resolve(name).stat().st_size > 0 for name in KIT_FILES)
    assert workspace.resolve("model.glb").read_bytes()[:4] == b"glTF"
    assert workspace.resolve("model.fbx").read_bytes()[:18] == b"Kaydara FBX Binary"
    assert json.loads(workspace.resolve("scene-report.json").read_text()) == report


def test_kit_optional_digit_chains_export_and_bend(tmp_path):
    data = prepare_kit("Mid-poly elf with visible fingers in an A-pose", [], None, None, lambda *_: None)
    data["spec"]["body"]["finger_rig"] = True
    _, report = render_kit(tmp_path, SandboxCfg(), lambda *_: None, data)
    assert report["body"]["anatomy"]["fingers"] == {"L": 5, "R": 5}
    assert all(report["body"]["anatomy"]["face"].values())
    assert report["roundtrip"]["bones"] == 41 and report["roundtrip"]["animated"]
    assert report["validity"]["status"] == "passed", report["validity"]


def test_druid_style_changes_mesh_and_silhouette(tmp_path):
    from PIL import Image

    from agentos.studios.scene.fidelity import silhouette_iou

    def stage(*_args):
        pass

    data = prepare_kit(DRUID, [], None, None, stage)
    for style, low, high in (("low", 1500, 4000), ("mid", 8000, 20000)):
        data["spec"]["body"]["style"] = style
        _, report = render_kit(tmp_path / style, SandboxCfg(), stage, data)
        assert low <= report["triangles"] <= high, report["triangles"]
        assert report["validity"]["status"] == "passed" and len(report["materials"]) == 1
        assert report["meshes"] == 1 if style == "low" else report["meshes"] > 1
        assert report["body"]["anatomy"]["fingers"] == {"L": 5, "R": 5}
        assert all(row["intersection_area_percent"] < 1 for row in report["clothing"] if row["name"] == "Штаны")
    with Image.open(tmp_path / "low/front.png") as low_view, Image.open(tmp_path / "mid/front.png") as mid_view:
        difference = 1 - silhouette_iou(low_view, mid_view)
    assert difference > .01
    (tmp_path / "style-comparison.json").write_text(json.dumps({"silhouette_difference": difference}))


@pytest.mark.parametrize(("prompt", "parts"), [
    ("Knight in idle pose with armor, sword and shield", {"sword", "shield"}),
    ("Elf with bow and a separate staff in an A-pose", {"staff", "bow"}),
    ("Courier carrying a handbag in an A-pose", {"hand_bag"}),
])
def test_kit_grips_and_measured_pose(tmp_path, prompt, parts):
    stage = lambda *_: None
    _, report = render_kit(tmp_path, SandboxCfg(), stage, prepare_kit(prompt, [], None, None, stage))
    assert report["validity"]["checks"]["arm_pose"], report["body"]
    assert set(report["grip_sockets"]) == parts
    for socket in report["grip_sockets"].values():
        assert socket["attached"] and socket["distance_m"] <= socket["eps_m"], socket
    if "shield" in parts:
        assert report["grip_sockets"]["shield"]["bone"] == "LowerArm.L"
        assert report["unity_readiness"]["passed"], report["unity_readiness"]["reasons"]
