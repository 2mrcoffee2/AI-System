from types import SimpleNamespace

import httpx
from PIL import Image

from agentos.core.config import Config
from agentos.studios.scene.kit_review import KIT_VIEWS, KitReview, rank_kit, review_kit
from agentos.tools.workspace import Workspace


def test_reviews_six_views_and_ranks(tmp_path):
    workspace = Workspace(tmp_path)
    for _, name in KIT_VIEWS:
        Image.new("RGB", (16, 16), "teal").save(tmp_path / name)
    config = Config.model_validate({"roles": {"vision": {"model": "qwen3-vl:4b"}}})
    report = {"prompt": "друид", "coverage": [{"feature": "листья", "status": "built"}],
              "body": {"checks": {"head_ratio": True}}, "rig_quality": {"status": "ok"}}

    def chat(role, messages, **options):
        assert role == "vision" and messages[0]["images"] and options["think"]
        return SimpleNamespace(content=KitReview(features=5, anatomy=4, silhouette=4, overall=4,
                                                defects=["не видна пряжка"], comment="Читаемый силуэт.").model_dump_json())

    router = SimpleNamespace(cfg=config, chat=chat)
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(
            200, json={"models": [{"name": "qwen3-vl:4b", "digest": "a1b29c246319abc"}]}))) as client:
        review = review_kit(workspace, report, router, client)
    assert review["status"] == "assessed" and review["overall"] == 4
    rank = rank_kit(report | {"kit_review": review})
    assert rank["total"] == 100 and rank["vision"] == 4
    # Оценка критика справочная — не должна влиять на total (best-of-N).
    low_vision = rank_kit(report | {"kit_review": review | {"overall": 1}})
    assert low_vision["total"] == rank["total"]
    router.cfg.roles.clear()
    assert review_kit(workspace, report, router, None) == {"status": "not_configured"}


def test_offline_ollama_reports_missing_resource_without_score(tmp_path):
    router = SimpleNamespace(cfg=Config.model_validate({"roles": {"vision": {"model": "qwen3-vl:4b"}}}))

    def offline(request):
        raise httpx.ConnectError("offline", request=request)

    with httpx.Client(transport=httpx.MockTransport(offline)) as client:
        result = review_kit(Workspace(tmp_path), {}, router, client)
    assert result["status"] == "not_configured" and "qwen3-vl:4b" in result["detail"]
    assert "overall" not in result


def test_calibrated_checklist_keeps_owner_rating_separate(tmp_path, monkeypatch):
    import json

    workspace = Workspace(tmp_path)
    monkeypatch.setattr("agentos.studios.scene.kit_review.CHECKLIST_RELIABLE", True)
    monkeypatch.setattr("agentos.studios.scene.kit_review.CHECKLIST_THRESHOLD", 4)
    for _, name in KIT_VIEWS:
        Image.new("RGB", (16, 16), "white").save(tmp_path / name)
    fields = ("face", "hands", "grip", "clothing", "proportions", "pose")
    answers = dict.fromkeys(fields, "yes") | {"defects": [], "comment": ""}

    def chat(role, messages, **options):
        assert options["num_ctx"] == 4096
        return SimpleNamespace(content=json.dumps(answers))

    router = SimpleNamespace(cfg=Config.model_validate({"roles": {"vision": {"model": "qwen3-vl:4b"}}}), chat=chat)
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(
            200, json={"models": [{"name": "qwen3-vl:4b", "digest": "a1b29c246319"}]}))) as client:
        for answer, expected in (("yes", True), ("no", False)):
            answers["face"] = answer
            review = review_kit(workspace, {"coverage": []}, router, client, checklist=True)
            assert review["reliability"] == "calibrated" and review["threshold"] == 4
            assert review["meets_threshold"] is expected and "owner" not in review


def test_checklist_rejects_missing_anatomy_and_counts_uncertainty():
    from agentos.studios.scene.kit_review import KitChecklist, checklist_score

    keys = ("face", "hands", "grip", "clothing", "proportions", "pose")
    scores = dict.fromkeys(keys, "yes") | {"defects": [], "comment": ""}
    assert checklist_score(KitChecklist.model_validate(scores), has_grip=True) == 5
    assert checklist_score(KitChecklist.model_validate(scores | {"face": "no"}), has_grip=False) == 2
    assert checklist_score(KitChecklist.model_validate(scores | {"grip": "no"}), has_grip=True) == 2
    uncertain = dict.fromkeys(keys, "unclear") | {"defects": [], "comment": ""}
    assert checklist_score(KitChecklist.model_validate(uncertain), has_grip=True) == 2


def test_retry_uses_schema_and_returns_no_score_on_exhaustion(tmp_path):
    import json

    from agentos.core.router import Router
    from agentos.studios.scene.kit_review import KitChecklist

    work = Workspace(tmp_path)
    for _, filename in KIT_VIEWS:
        Image.new("RGB", (8, 8)).save(work.resolve(filename))
    answers = dict.fromkeys(("face", "hands", "grip", "clothing", "proportions", "pose"), "yes")
    answers.update(defects=[], comment="видно")
    replies = iter(["{}", "не JSON", "```json\n" + repr(answers) + "\n```", None, None, None])
    cfg = Config.model_validate({"roles": {"vision": {"model": "qwen3-vl:4b"}}})
    def transport(req):
        if req.url.path.endswith("/tags"):
            return httpx.Response(200, json={"models": [{"name": "qwen3-vl:4b", "digest": "a1b29c246319"}]})
        request = json.loads(req.content)
        assert request["format"] == KitChecklist.model_json_schema() and request["options"]["temperature"] == 0
        response = next(replies)
        if response is None:
            raise httpx.ReadTimeout("timeout", request=req)
        return httpx.Response(200, json={"message": {"content": response}})
    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        router = Router(cfg, client)
        result = review_kit(work, {"coverage": []}, router, client, checklist=True)
        assert result["overall"] == 5 and result["attempts"] == 3
        result = review_kit(work, {"coverage": []}, router, client, checklist=True)
        assert result["status"] == "unavailable" and result["attempts"] == 3 and "overall" not in result
