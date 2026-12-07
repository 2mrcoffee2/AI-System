from types import SimpleNamespace

import pytest

from agentos.core.router import StructuredOutputError
from agentos.studios.scene.character_kit import prepare_kit
from agentos.studios.scene.character_sheet import CharacterSheet
from agentos.studios.scene.scene_coverage import FeatureRequest

DRUID = ("Stylized 3D character model of a forest druid in a leafy cloak and simple leather tunic, "
         "standing in an A-pose, full body, mid-poly game character, chunky stylized leaves, "
         "smooth unified mesh, simple pouch on belt, no small twigs or grass details, "
         "isolated on plain white background.")


class Router:
    cfg = SimpleNamespace(roles={"fast": object()})

    def role(self, name):
        return SimpleNamespace(model="fake-fast")

    def chat(self, role, messages, *, schema, **kwargs):
        if schema is FeatureRequest:
            return SimpleNamespace(parsed=FeatureRequest(features=[{"feature": "forest druid", "quote": "forest druid"},
                                                {"feature": "cloak", "quote": "leafy cloak"}]))
        assert schema is CharacterSheet
        return SimpleNamespace(parsed=CharacterSheet(name="Druid", pose="T", torso={"id": "jacket"}))


@pytest.mark.parametrize("router", [None, Router()])
def test_druid_explicit_slots_override_defaults(router):
    data = prepare_kit(DRUID, [], None, router, lambda *args: None)
    spec = data["spec"]
    assert spec["pose"] == "A" and spec["body"]["style"] == "mid"
    assert spec["cloak"]["leaves"] and spec["torso"]["id"] == "tunic"
    assert spec["torso"]["material"] == "leather" and spec["bag"]["id"] == "belt_pouch"
    assert data["interpreter"] == ("fake-fast" if router else "rules")


def test_bad_part_diagnostic(monkeypatch):
    original = Router.chat

    def invalid(self, role, messages, *, schema, **kwargs):
        if schema is CharacterSheet:
            raise StructuredOutputError("invalid", detail="Неизвестная часть «jetpack». Допустимые части: backpack")
        return original(self, role, messages, schema=schema, **kwargs)

    monkeypatch.setattr(Router, "chat", invalid)
    with pytest.raises(StructuredOutputError, match="invalid") as error:
        prepare_kit("Explorer with jetpack", [], None, Router(), lambda *args: None)
    assert "Допустимые части: backpack" in error.value.detail
