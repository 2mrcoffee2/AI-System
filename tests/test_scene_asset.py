"""Регрессии выбора маршрута и ограниченного разбора ответа Ollama."""

from io import BytesIO
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from agentos.core.router import StructuredOutputError
from agentos.studios.scene.scene_asset import (
    AssetSpec,
    ReferenceObservation,
    build_asset_spec,
    explicit_design,
    render_asset,
    scene_route,
    structured_scene,
)
from agentos.studios.scene.scene_diagnostics import scene_failure
from agentos.studios.scene.scene_templates import (
    PlateParameters,
    catalog,
    plate_from_dimensions,
)
from agentos.tools.base import ToolError

OAK_PROMPT = (
    "Stylized 3D tree model of an oak tree, mid-poly game asset, thick gnarled trunk "
    "with exposed roots, lush canopy made of chunky rounded foliage clusters, clean "
    "topology, smooth stylized shapes, no individual small leaves, hand-painted texture "
    "style, isolated on a plain white background."
)


def _asset_fields(kind):
    return {"name": "Объект", "kind": kind, "primary": "#4B3621", "secondary": "#2E7D32", "accent": "#1B5E20",
            "face": "#000000", "height_m": 4.0, "build": "balanced", "head_size": 1.0, "limb_length": 1.0,
            "style": "rounded", "pose": "neutral", "outfit": "plain", "mask": False, "boots": False,
            "backpack": False, "antennae": 0, "ears": "round", "tail": "none", "horns": False, "rigged": False,
            "inferred": [], "unsupported": []}


class _BadKindRouter:
    """Подставной роутер: всегда возвращает заданный (неверный для режима) kind."""

    cfg = SimpleNamespace(roles={"fast": object()})

    def __init__(self, kind):
        self.kind = kind

    def chat(self, role, messages, **kwargs):
        return SimpleNamespace(parsed=AssetSpec.model_validate(_asset_fields(self.kind)))

    def role(self, name):
        return SimpleNamespace(model="fake-model")


@pytest.mark.parametrize("bad_kind", ["humanoid", "quadruped", "robot"])
def test_oak_tree_prop_keeps_tree_kind_despite_bad_model_answer(bad_kind):
    """G.3: модель может перепутать kind (humanoid/quadruped) — дерево всё равно дерево."""
    spec, _observation, _model = build_asset_spec(
        OAK_PROMPT, [], None, "prop", _BadKindRouter(bad_kind), lambda *a: None)
    assert spec.kind == "tree"


def test_character_mode_still_relies_on_model_kind():
    """Персонаж по-прежнему идёт по CHARACTERS (решает модель, не ключевые слова)."""
    spec, _observation, _model = build_asset_spec(
        "Masked human explorer in armor, a-pose", [], None, "character",
        _BadKindRouter("humanoid"), lambda *a: None)
    assert spec.kind == "humanoid"


def test_mismatched_kind_error_names_model_choice_and_expectation():
    with pytest.raises(ToolError, match=r"модель выбрала «tree».*режима «character».*персонаж"):
        build_asset_spec("Masked human explorer", [], None, "character",
                         _BadKindRouter("tree"), lambda *a: None)


@pytest.mark.parametrize(("prompt", "kind"), [
    ("Stylized 3D tree model of an oak tree, game asset", "tree"),
    ("Дерево дуб для игровой сцены", "tree"),
    ("A small lantern prop, game asset", "lantern"),
    ("Деревянный ящик, игровой объект", "crate"),
    ("Wooden barrel prop", "barrel"),
])
def test_explicit_design_detects_prop_kind_from_keywords(prompt, kind):
    assert explicit_design(prompt)["kind"] == kind


def test_openscad_organic_failure_suggests_blender_or_prop_mode():
    failure = scene_failure("model", 1, "stuck", backend="openscad", description=OAK_PROMPT)
    assert "Blender" in failure["next_step"] and "игровой объект" in failure["next_step"]
    assert "проверьте модели" not in failure["next_step"].lower()


def test_openscad_non_organic_failure_keeps_generic_message():
    failure = scene_failure("model", 1, "stuck", backend="openscad", description="Mounting plate")
    assert "Blender" not in failure["next_step"]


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


def test_render_asset_adds_fidelity_against_reference_photo(tmp_path, monkeypatch):
    """H.5: с референсным фото report несёт fidelity рядом с валидностью; без фото — не несёт."""
    from PIL import Image

    def fake_scene_tools(ws, executor):
        assert executor.image == "agentos-sandbox:3d-assets" and not executor.allow_network

        class Scene:
            def render_asset(self, generator):
                Image.new("RGB", (32, 32), (255, 255, 255)).save(ws.root / "front.png")
                (ws.root / "scene-report.json").write_text(
                    '{"triangles": 10, "roundtrip": {"ok": true}}', encoding="utf-8")
        return Scene()

    monkeypatch.setattr("agentos.studios.scene.scene_asset.SceneTools", fake_scene_tools)
    sandbox = SimpleNamespace(memory="1g", cpus=1.0)
    reference = Image.new("RGB", (32, 32), (255, 255, 255))
    reference_bytes = BytesIO()
    reference.save(reference_bytes, "PNG")

    _ws, report = render_asset(tmp_path / "with-ref", sandbox, lambda *a: None,
                               {"spec": {}}, reference_bytes.getvalue())
    assert report["fidelity"] == {"silhouette_iou": 1.0, "color_delta": None}

    _, report_no_ref = render_asset(tmp_path / "without-ref", sandbox, lambda *a: None, {"spec": {}})
    assert "fidelity" not in report_no_ref
