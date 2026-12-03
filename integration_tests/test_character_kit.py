"""Проверка настоящей сборки и экспорта конструктора."""

import json

import pytest

from agentos.character_kit import KIT_FILES, prepare_kit, render_kit
from agentos.config import SandboxCfg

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
    assert len(report["materials"]) <= 12
    assert not [row for row in report["coverage"] if row["status"] == "missing"]
    assert {row["id"] for row in report["parts"]} >= {"cloak_long", "cloak_leaves", "tunic", "belt_pouch"}
    assert all(workspace.resolve(name).stat().st_size > 0 for name in KIT_FILES)
    assert workspace.resolve("model.glb").read_bytes()[:4] == b"glTF"
    assert workspace.resolve("model.fbx").read_bytes()[:18] == b"Kaydara FBX Binary"
    assert json.loads(workspace.resolve("scene-report.json").read_text()) == report
