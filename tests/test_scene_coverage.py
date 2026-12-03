from types import SimpleNamespace

from agentos.router import AgentOSError
from agentos.scene_coverage import (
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
        return SimpleNamespace(parsed=schema(features=["cloak", "кожаная фактура"]))


def test_structured_and_rules_union():
    requested = requested_features("Друид с плащом из листьев, туникой и сумкой на поясе", router=Router())
    assert requested == ["druid", "cloak", "leaves", "tunic", "pouch", "belt", "leather"]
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
