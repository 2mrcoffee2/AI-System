import pytest

from agentos.core.config import PrintCfg, SandboxCfg
from agentos.studios.scene.figurine import FigurineSettings, prepare_figurine
from agentos.tools.base import ToolError


def test_figures_reject_bad_clearances_and_glb(tmp_path):
    with pytest.raises(ValueError, match="толще"):
        FigurineSettings(base_mm=3, hollow_wall_mm=3)
    (tmp_path / "wrong.glb").write_bytes(b"not glb")
    with pytest.raises(ToolError, match="бинарным GLB"):
        prepare_figurine(tmp_path, "wrong.glb", SandboxCfg(), PrintCfg(), FigurineSettings())
    assert not (tmp_path / "figurine.stl").exists()
