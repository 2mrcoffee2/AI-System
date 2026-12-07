"""Ограниченная форма проходит настоящее измерение в Blender."""

import pytest

from agentos.core.config import SandboxCfg
from agentos.studios.scene.part_forge import generate_candidate

pytestmark = pytest.mark.docker


def test_candidate_in_blender(tmp_path):
    ws, data = generate_candidate(tmp_path, "fixture", "накладка", "head",
                                  "def generate():\n    return [('box',0,0,0,.10,.08,.07),('bevel',.005)]",
                                  "fixture", "2026-12-04", SandboxCfg())
    assert data["geometry"]["valid"] and data["geometry"]["triangles"] > 12
    assert ws.resolve("front.png").is_file()
