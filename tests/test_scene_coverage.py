from types import SimpleNamespace

from agentos.core.router import AgentOSError
from agentos.studios.scene.scene_coverage import (
    FeatureRequest,
    coverage,
    keyword_features,
    legacy_evidence,
    requested_features,
)


class Router:
    cfg = SimpleNamespace(roles={"fast": object()})

    def chat(self, role, messages, *, schema, **kwargs):
        assert role == "fast" and schema is FeatureRequest and len(messages) == 2
        return SimpleNamespace(parsed=schema(features=[{"feature": "cloak", "quote": "плащом"},
            {"feature": "замшевая отделка", "quote": "замшевой отделкой"},
            {"feature": "smooth_unified_mesh", "quote": "единой сеткой"},
            {"feature": "shield", "quote": "плащом"},
        ]))


def test_structured_and_rules_union():
    requested = requested_features("Друид с плащом из листьев, туникой и сумкой на поясе, с единой сеткой и замшевой отделкой", router=Router())
    assert requested == ["druid", "cloak", "leaves", "tunic", "pouch", "belt", "unified_mesh", "замшевая отделка"]
    result = {row["id"]: row for row in coverage(requested, legacy_evidence({
        "kind": "humanoid", "outfit": "plain", "satchel": True,
    }))}
    assert result["cloak"]["status"] == result["leaves"]["status"] == "missing"
    assert result["pouch"]["part"] == "satchel"
    assert result["tunic"]["status"] == "approximated"


def test_rules_when_unavailable(monkeypatch):
    def unavailable(*args, **kwargs):
        raise AgentOSError("offline")

    router = Router()
    monkeypatch.setattr(router, "chat", unavailable)
    assert requested_features("Full body in A-pose, no cape or leaves", ["метка"], router) == [
        "a_pose", "full_body", "метка",
    ]
    assert keyword_features("без плаща, с туникой и рюкзаком") == ["tunic", "backpack"]


def test_kit_druid_requirements_exclude_style_and_preserve_negative_clause():
    from agentos.studios.scene.scene_coverage import kit_requirements

    prompt = ("Stylized 3D character model of a forest druid in a leafy cloak and simple leather tunic, "
              "standing in an A-pose, full body, mid-poly game character, chunky stylized leaves, "
              "smooth unified mesh, simple pouch on belt, no small twigs or grass details, "
              "isolated on plain white background.")
    features, negatives = kit_requirements(prompt, ["style"])
    assert features == ["druid", "cloak", "leaves", "tunic", "pouch", "belt", "a_pose", "leather"]
    assert negatives == ["small twigs or grass details"]
