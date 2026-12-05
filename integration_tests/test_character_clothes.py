"""Выкройка во всех пяти пропорциях проверяется на фактической сетке Blender."""

import pytest

from agentos.character_kit import prepare_kit, render_kit
from agentos.config import SandboxCfg

pytestmark = pytest.mark.docker


@pytest.mark.parametrize("profile", ["slim", "balanced", "heavy", "feminine", "child"])
def test_tunic_clearance_in_motion(tmp_path, profile):
    def stage(*_args):
        pass

    data = prepare_kit("Mid-poly druid in a tunic, A-pose", [], None, None, stage)
    body = data["spec"]["body"]
    if profile == "child":
        body.update(species="child", chibi=True, height_m=1.10, build="slim")
    else:
        body.update(build=profile)
    _, report = render_kit(tmp_path, SandboxCfg(), stage, data)
    top = next(row for row in report["clothing"] if row["name"] == "Туника")
    assert set(top["regions_percent"]) == {"sleeves", "shoulders", "hem", "torso"}
    assert top["open_edges"] == 0 and top["intersection_area_percent"] < 1, top
    assert set(top["posed_percent"]) == {"8", "16"}
    assert max(top["posed_percent"].values()) < 1 and report["body"]["checks"]["deformation"], top
