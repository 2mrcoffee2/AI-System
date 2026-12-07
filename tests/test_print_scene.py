import pytest

from agentos.core.config import PrintCfg, SandboxCfg
from agentos.studios.scene.print_scene import inspect_print
from agentos.tools.base import ToolError


def test_default_print_settings_and_limits():
    cfg = PrintCfg()
    assert cfg.volume_mm == (200, 200, 200)
    with pytest.raises(ValueError):
        PrintCfg(volume_mm=(180, 120, 0))


def test_analyzer_requires_workspace_stl_and_new_export(tmp_path):
    with pytest.raises(ToolError, match="укажите STL"):
        inspect_print(tmp_path, "absent.stl", SandboxCfg(), PrintCfg())
    (tmp_path / "sample.stl").touch()
    (tmp_path / "model.3mf").write_bytes(b"previous")
    with pytest.raises(ToolError, match="новым файлом"):
        inspect_print(tmp_path, "sample.stl", SandboxCfg(), PrintCfg())
    assert (tmp_path / "model.3mf").read_bytes() == b"previous"


def test_default_repository_print_profile_and_old_override():
    from pathlib import Path

    from agentos.core.config import load_config

    config = load_config(Path(__file__).parents[1] / "config.yaml")
    profile = config.print.analysis_settings()
    assert profile["volume_mm"] == (220, 220, 250)
    assert (profile["nozzle_mm"], profile["layer_mm"], profile["min_wall_mm"]) == (.4, .2, .8)
    custom = PrintCfg(profile=config.print.profile, min_wall_mm=1.4)
    assert custom.analysis_settings()["min_wall_mm"] == 1.4
