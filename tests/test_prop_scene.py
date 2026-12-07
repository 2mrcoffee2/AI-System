from types import SimpleNamespace

import pytest

from agentos.studios.scene.prop_scene import prepare_prop
from agentos.studios.scene.prop_sheet import (
    PROP_WORDS,
    PropParameters,
    PropSheet,
    prop_kind,
)
from agentos.studios.scene.scene_asset import scene_route
from agentos.studios.scene.scene_coverage import FeatureRequest


@pytest.mark.parametrize(("text", "kind"), [
    ("Oak tree, thick gnarled trunk", "tree"), ("Колодец с воротом", "well"),
    ("wooden crate with a lantern", "crate"), ("небольшая лесная хижина", "house"),
    ("Деревянный ящик", "crate"), ("road sign on a post", "sign"),
    ("wooden stool", "stool"), ("Стул со спинкой", "chair"),
])
def test_route_kind(text, kind):
    assert prop_kind(text) == kind
    assert scene_route("auto", None, text, None, None)[1] == "prop"


def test_prop_model_only_selects_parameters():
    def chat(role, messages, **kwargs):
        schema = kwargs["schema"]
        if schema is FeatureRequest:
            return SimpleNamespace(parsed=FeatureRequest(features=[]))
        assert schema is PropParameters
        return SimpleNamespace(parsed=PropParameters(count=5, height_m=3.8))

    router = SimpleNamespace(cfg=SimpleNamespace(roles={"fast": True}), chat=chat,
                             role=lambda _: SimpleNamespace(model="fake"))
    data = prepare_prop("Oak with roots", [], router, lambda *a: None, dimensions_mm=(2000, 1500, 3500))
    assert data["spec"]["kind"] == "tree" and data["spec"]["height_m"] == 3.5
    # Передача анкеты параметров отдельно от детерминированной категории.
    from agentos.studios.scene.prop_sheet import rule_parameters

    assert "kind" not in rule_parameters("tree", "oak").model_dump()
    assert len(PROP_WORDS) >= 20
    with pytest.raises(ValueError):
        PropSheet(kind="tree", width_m=0)
    inferred = prepare_prop("Oak with roots", [], router, lambda *a: None)
    assert inferred["spec"]["kind"] == "tree" and inferred["spec"]["height_m"] == 3.8
    assert inferred["spec"]["count"] == 5 and inferred["interpreter"] == "fake"
