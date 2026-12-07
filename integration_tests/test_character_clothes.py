"""Выкройка во всех пяти пропорциях проверяется на фактической сетке Blender."""

import pytest

from agentos.core.config import SandboxCfg
from agentos.studios.scene.character_kit import prepare_kit, render_kit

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
    anatomy = report["body"]["anatomy"]
    assert anatomy["fingers"] == {"L": 5, "R": 5} and all(anatomy["face"].values())
    assert anatomy["detail_triangles"]["hands"] >= 150 and anatomy["detail_triangles"]["head"] >= 100
    assert set(top["regions_percent"]) == {"sleeves", "shoulders", "hem", "torso"}
    assert top["open_edges"] == 0 and top["intersection_area_percent"] < 1, top
    assert set(top["posed_percent"]) == {"8", "16"}
    assert max(top["posed_percent"].values()) < 1 and report["body"]["checks"]["deformation"], top
    assert set(top["poses"]) == {"rest", "step", "arm_raised", "squat", "lean"}
    assert top["poses"]["rest"]["self_crossings"] == 0
    assert top["poses"]["rest"]["max_stretch"] == pytest.approx(1, abs=.0001)
    assert top["poses"]["arm_raised"]["max_stretch"] > 1
