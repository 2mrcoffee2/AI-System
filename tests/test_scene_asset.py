"""Регрессии выбора маршрута и ограниченного разбора ответа Ollama."""

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from agentos.router import StructuredOutputError
from agentos.scene_asset import (
    AssetSpec,
    ReferenceObservation,
    scene_route,
    structured_scene,
)
from agentos.scene_templates import PlateParameters, catalog, plate_from_dimensions


def test_auto_respects_print_character_and_explicit_engine():
    assert scene_route("auto", None, "printable mounting plate", (80, 36, 6), 2) == ("openscad", None, True)
    assert scene_route("auto", None, "Masked human explorer", None, None) == ("blender", "character", True)
    assert scene_route("auto", None, "Lantern", None, None) == ("blender", "prop", True)
    assert scene_route("auto", None, "A moon base", None, None) == ("blender", None, True)
    assert scene_route("openscad", None, "Robot", None, None) == ("openscad", None, False)


def test_reference_interpretation_retries_once_with_explicit_budget():
    observed = ReferenceObservation(silhouette="Robot", proportions="Compact", primary="#35B4AE",
                                    secondary="#253747", accent="#FAAA42", materials=["Metal"],
                                    clothing=[], accessories=["Two antennae"], inferred=["Rear battery"])
    calls = []
    stages = []

    def chat(role, messages, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise StructuredOutputError("truncated", detail="достигнут лимит вывода")
        return SimpleNamespace(parsed=observed)

    assert structured_scene(SimpleNamespace(chat=chat), "vision", [], ReferenceObservation,
                            lambda *args: stages.append(args), "describe_photo", vision=True) is observed
    assert stages == [("describe_photo", 1), ("describe_photo", 2)]
    assert all(call["max_retries"] == 0 for call in calls)
    assert not calls[0]["think"] and calls[1]["think"] and calls[1]["num_predict"] > calls[0]["num_predict"]


def test_spec_requires_all_geometry_values_and_plate_rejects_collision():
    with pytest.raises(ValidationError, match="backpack"):
        AssetSpec.model_validate({"name": "Explorer", "kind": "humanoid", "primary": "#FAAA42"})
    with pytest.raises(ValidationError, match="2 мм до края"):
        PlateParameters(width_mm=60, spacing_mm=56, diameter_mm=6)
    assert {entry["id"] for entry in catalog()} == {"organizer", "mounting-plate"}
    assert plate_from_dimensions("Mounting plate, hole spacing 48 mm", (80.0, 36.0, 6.0), 2, 6.0) == {
        "width_mm": 80, "depth_mm": 36, "height_mm": 6, "spacing_mm": 48, "diameter_mm": 6,
    }
