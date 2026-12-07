"""Состав прогона конструктора и отдельная оценка Qwen3-VL."""

import json
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from agentos.studios.scene.eval_3d import (
    dry_run,
    load_requests,
    score_row,
    score_with_vision,
)

REQUESTS = Path(__file__).parents[1] / "evals" / "3d" / "run1.json"


def test_kit_requests_schedule_only_characters():
    requests = load_requests(REQUESTS)
    assert Counter(item.mode for item in requests) == {"character": 10, "prop": 10, "print": 10}
    assert all(item.dimensions_mm for item in requests if item.mode == "print")
    assert any(item.id == "forest-druid" and "leafy cloak" in item.prompt for item in requests)
    plan = dry_run(requests, path="kit")
    assert sum("запланировано, без запуска" in line for line in plan) == 20
    assert "10 строк × 4 вида" in plan[-1]


def test_visual_checklist_is_advisory(tmp_path):
    request = load_requests(REQUESTS)[0]
    row = score_row(request, status="rendered")
    defects = dict.fromkeys(("extra_or_missing_limbs", "tears", "floating_parts", "distorted_face"), "absent")

    def chat(role, messages, **kwargs):
        assert role == "vision" and len(messages[0]["images"]) == 1
        assert "four views" in messages[0]["content"] and kwargs["think"]
        result = {"overall": 4, "comment": "Кисти упрощены.", **defects}
        return SimpleNamespace(content="```json\n" + json.dumps(result) + "\n```")

    router = SimpleNamespace(cfg=SimpleNamespace(roles={"vision": object()}), chat=chat)
    vision = score_with_vision(row, request, router, tmp_path, path="kit")
    assert vision["defects"] == defects and vision["overall"] == 4
    finalized = score_row(request, status="rendered", vision=vision)
    assert finalized["vision_average"] == 4
    assert finalized["quality"]["status"] == "not_assessed"


def test_kit_eval_recovers_from_rejected_model_sheet(tmp_path, monkeypatch):
    from agentos.core.router import StructuredOutputError
    from agentos.studios.scene import eval_3d

    requested = load_requests(REQUESTS)[0]
    real_prepare = eval_3d.prepare_kit

    def prepare(prompt, features, reference, router, stage):
        if router is not None:
            raise StructuredOutputError("Ошибка анкеты", detail="Неизвестная часть «jetpack»")
        return real_prepare(prompt, features, reference, None, stage)

    def render(work, sandbox, stage, data, reference):
        assert data["interpreter"] == "rules" and "jetpack" in data["interpreter_fallback"]
        assert data["spec"]["cloak"]["leaves"]
        return SimpleNamespace(root=tmp_path), data

    monkeypatch.setattr(eval_3d, "prepare_kit", prepare)
    monkeypatch.setattr(eval_3d, "render_kit", render)
    result = eval_3d.render_request(requested, tmp_path / "out", tmp_path / "work", object(), None, path="kit")
    assert result["report"]["interpreter"] == "rules"
