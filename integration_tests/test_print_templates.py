"""Компиляция всех встроенных шаблонов в OpenSCAD."""

import json
import shlex

import pytest

from agentos.core.config import SandboxCfg
from agentos.studios.scene.print_templates import PRINT_DESIGNS, print_source
from agentos.studios.scene.scene_templates import render_organizer, template_record
from agentos.tools.sandbox import DockerExecutor
from agentos.tools.workspace import Workspace

pytestmark = pytest.mark.docker


def test_catalog_compiles_to_closed_stl(tmp_path):
    ws = Workspace(tmp_path)
    for identifier, design in PRINT_DESIGNS.items():
        (tmp_path / f"{identifier}.scad").write_bytes(print_source(identifier, design.schema()))
    command = "set -e; for name in " + shlex.join(PRINT_DESIGNS) + """; do
        openscad --hardwarnings --export-format binstl -o "$name.stl" "$name.scad" >&2
        python -c 'import sys,trimesh; m=trimesh.load(sys.argv[1]); assert m.is_watertight and m.is_winding_consistent and m.volume>0, sys.argv[1]' "$name.stl"
    done"""
    result = DockerExecutor(ws, "agentos-sandbox:3d").run(command, 220)
    assert result.exit_code == 0, result.format(220)


def test_lidded_box_rebuild_isolated(tmp_path):
    kind = "lidded-box"
    schema = PRINT_DESIGNS[kind].schema
    first = render_organizer(template_record(schema(), template_id=kind), tmp_path / "first",
                             SandboxCfg(), lambda *a: None)
    with pytest.raises(ValueError):
        render_organizer({"id": kind, "version": 1, "parameters": {"depth_mm": 8, "wall_mm": 7}},
                         tmp_path / "bad", SandboxCfg(), lambda *a: None)
    assert first.geometry["shells"] == 2 and (first.workspace / first.mesh).is_file()
    assert json.loads(json.dumps(first.geometry))["watertight"]
