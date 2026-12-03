from types import SimpleNamespace

import pytest

from agentos.prop_scene import prepare_prop
from agentos.prop_sheet import PROP_WORDS, PropParameters, PropSheet, prop_kind
from agentos.scene_asset import scene_route


@pytest.mark.parametrize(("text", "kind"), [
    ("Oak tree, thick gnarled trunk", "tree"), ("Колодец с воротом", "well"),
    ("wooden crate with a lantern", "crate"), ("небольшая лесная хижина", "house"),
    ("Деревянный ящик", "crate"), ("road sign on a post", "sign"),
])
def test_route_kind(text, kind):
    assert prop_kind(text) == kind
    assert scene_route("auto", None, text, None, None)[1] == "prop"


def test_prop_model_only_selects_parameters():
    def chat(role, messages, **kwargs):
        assert kwargs["schema"] in {PropParameters}
        return SimpleNamespace(parsed=PropParameters(count=5))

    router = SimpleNamespace(cfg=SimpleNamespace(roles={"fast": True}), chat=chat,
                             role=lambda _: SimpleNamespace(model="fake"))
    data = prepare_prop("Oak with roots", [], None, lambda *a: None, dimensions_mm=(2000, 1500, 3500))
    assert data["spec"]["kind"] == "tree" and data["spec"]["height_m"] == 3.5
    # Передача анкеты параметров отдельно от детерминированной категории.
    from agentos.prop_sheet import rule_parameters

    assert "kind" not in rule_parameters("tree", "oak").model_dump()
    assert len(PROP_WORDS) >= 20
    with pytest.raises(ValueError):
        PropSheet(kind="tree", width_m=0)
    assert router.chat("fast", [], schema=PropParameters).parsed.count == 5
