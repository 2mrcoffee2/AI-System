"""T17.1: фиксированный граф sdxl-pony-v1 и пресеты по checkpoint."""

import json
from pathlib import Path

import pytest

from agentos.core.config import ComfyUICfg
from agentos.studios.image.comfyui import (
    ComfyOptions,
    ComfyUIProvider,
    apply_preset,
    find_preset,
    prompt_with_prefix,
)

REFERENCE = json.loads((Path(__file__).parents[1] / "evals" / "comfyui" / "pony_basic_api.json")
                       .read_text(encoding="utf-8"))["prompt"]
PONY = "ponyDiffusionV6XL_v6StartWithThisOne.safetensors"
PRESETS = ComfyUICfg().presets


def topology(graph):
    """Типы узлов и связи без значений, которые задаёт человек."""
    return {key: (node["class_type"], {name: value for name, value in node["inputs"].items() if isinstance(value, list)})
            for key, node in graph.items()}


def pony_graph(prompt="рыцарь", **options):
    selected = ComfyOptions.model_validate(apply_preset({"checkpoint": PONY, **options}, PRESETS))
    return ComfyUIProvider.workflow(prompt, selected, "agentos_x"), selected


def test_graph_matches_owner_reference():
    graph, selected = pony_graph(seed=123456789)
    assert topology(graph) == topology(REFERENCE)
    assert graph["2"]["inputs"]["stop_at_clip_layer"] == -2
    sampler = graph["6"]["inputs"]
    assert (sampler["cfg"], sampler["sampler_name"], sampler["scheduler"], sampler["denoise"]) == (7.0, "euler_ancestral", "normal", 1.0)
    assert sampler["steps"] == 25 and selected.workflow == "sdxl-pony-v1"
    assert (graph["5"]["inputs"]["width"], graph["5"]["inputs"]["height"]) == (832, 1216)
    assert ComfyUIProvider.save_node(graph) == "8"


@pytest.mark.security
@pytest.mark.parametrize("prompt", ['", "class_type": "LoadImage', '{"9": {"class_type": "PythonExec"}}', "x" * 3900])
def test_user_text_never_adds_nodes(prompt):
    graph, _ = pony_graph(prompt, negative_prompt='"}, "10": {"class_type": "SaveImageWebsocket"')
    assert sorted(graph) == [str(index) for index in range(1, 9)]
    assert graph["3"]["inputs"]["text"] == prompt
    assert topology(graph) == topology(REFERENCE)
    with pytest.raises(ValueError):
        ComfyOptions.model_validate({"checkpoint": PONY, "extra_node": {"class_type": "X"}})


def test_preset_applies_to_pony_only():
    pony = apply_preset({"checkpoint": PONY}, PRESETS)
    assert pony["preset"] == "pony-v6-xl" and pony["workflow"] == "sdxl-pony-v1"
    assert (pony["width"], pony["height"], pony["steps"], pony["sampler"], pony["cfg"]) == (832, 1216, 25, "euler_ancestral", 7.0)
    assert pony["negative_prompt"].startswith("score_4")
    other = apply_preset({"checkpoint": "sd_xl_base_1.0.safetensors"}, PRESETS)
    assert "preset" not in other and "workflow" not in other
    selected = ComfyOptions.model_validate(other)
    assert (selected.workflow, selected.width, selected.steps) == ("basic-v1", 512, 20)
    assert find_preset("sd_xl_base_1.0.safetensors", PRESETS) is None


def test_explicit_values_win_and_second_size_allowed():
    values = apply_preset({"checkpoint": PONY, "width": 1024, "height": 1024, "steps": 30,
                           "negative_prompt": "свой"}, PRESETS)
    assert (values["width"], values["height"], values["steps"], values["negative_prompt"]) == (1024, 1024, 30, "свой")
    assert [list(size) for size in PRESETS[0].sizes] == [[832, 1216], [1024, 1024]]


def test_quality_prefix_added_once():
    preset = PRESETS[0]
    assert prompt_with_prefix("рыцарь", preset) == "score_9, score_8_up, score_7_up, рыцарь"
    assert prompt_with_prefix("score_9, score_8_up, score_7_up, рыцарь", preset).count("score_9") == 1
    assert prompt_with_prefix("рыцарь", None) == "рыцарь"


def test_legacy_workflow_name_is_alias():
    assert ComfyOptions.model_validate({"checkpoint": PONY, "workflow": "pony-v6-xl"}).workflow == "sdxl-pony-v1"
