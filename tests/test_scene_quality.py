"""F3.2: качество рядом с валидностью в 3D-отчёте и в панели."""

import json
from pathlib import Path

from agentos.studios.scene.scene_asset import (
    CRITERION_KEYS,
    QUALITY_UNRATED,
    quality_state,
    report_with_quality,
)

STATIC = Path(__file__).parents[1] / "agentos" / "panel" / "static"


def test_report_keeps_validity_and_adds_a_separate_quality_field():
    report = {"triangles": 24_000, "roundtrip": {"triangles": 24_000, "bones": 18}, "meshes": 1}
    enriched = report_with_quality(report)
    assert enriched["triangles"] == 24_000 and enriched["roundtrip"]["bones"] == 18
    assert enriched["quality"]["status"] == "not_assessed"
    assert enriched["quality"]["average"] is None
    assert enriched["quality"]["detail"] == QUALITY_UNRATED
    assert "не значит" in QUALITY_UNRATED


def test_quality_becomes_assessed_only_with_every_criterion():
    scores = dict.fromkeys(CRITERION_KEYS, 3)
    assert report_with_quality({}, scores)["quality"] == {
        "status": "assessed", "scores": scores, "average": 3.0, "source": None,
        "detail": "Средняя оценка качества 3.0 из 5 по 7 критериям"}
    for missing in CRITERION_KEYS:
        partial = {key: 3 for key in CRITERION_KEYS if key != missing}
        assert quality_state(partial)["status"] == "not_assessed"
    assert quality_state({key: True for key in CRITERION_KEYS})["status"] == "not_assessed"


def test_panel_result_of_an_asset_run_carries_quality(monkeypatch):
    """Поле результата задаётся там же, где сообщается об успешной сборке."""
    source = (Path(__file__).parents[1] / "agentos" / "panel" / "routes_scene.py").read_text(encoding="utf-8")
    assert '"visual_review": False, "quality": quality_state()' in source
    assert "report_with_quality(json.loads(content))" in source


def test_panel_shows_quality_as_its_own_row():
    scene = (STATIC / "scene.js").read_text(encoding="utf-8")
    assert "'Валидность · импорт GLB'" in scene
    assert "'Качество'" in scene
    assert "«собрана и валидна» не значит «хорошая»" in scene


def test_quality_state_survives_json_round_trip():
    state = quality_state(dict.fromkeys(CRITERION_KEYS, 5), source="owner")
    assert json.loads(json.dumps(state, ensure_ascii=False)) == state
    assert state["average"] == 5.0 and state["source"] == "owner"
