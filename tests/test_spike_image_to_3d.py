"""F3.3: стенд замера image-to-3D — заготовки целы, числа не выдуманы."""

import json
import re
from pathlib import Path

import pytest

from agentos.core.config import PONY_NEGATIVE, PONY_PREFIX
from agentos.studios.scene.scene_asset import CRITERIA

SPIKE = Path(__file__).parents[1] / "scripts" / "spike_image_to_3d"
CANDIDATES = {"hunyuan3d_2_mini.json": "Hunyuan3D 2 (mini)", "triposr.json": "TripoSR",
              "stable_fast_3d.json": "Stable Fast 3D"}


@pytest.mark.parametrize("name", sorted(CANDIDATES))
def test_workflow_is_valid_api_json_with_named_nodes(name):
    data = json.loads((SPIKE / "workflows" / name).read_text(encoding="utf-8"))
    assert data["_candidate"] == CANDIDATES[name]
    assert "Не запускалось" in data["_source"] and "object_info" in data["_source"] or "README" in data["_source"]
    nodes = data["prompt"]
    assert nodes, "граф пуст"
    for node_id, node in nodes.items():
        assert re.fullmatch(r"\d+", node_id)
        assert node["class_type"] and isinstance(node["inputs"], dict)
        for value in node["inputs"].values():
            if isinstance(value, list) and len(value) == 2 and isinstance(value[1], int):
                assert value[0] in nodes, f"{name}: ссылка на отсутствующий узел {value[0]}"
    assert any(node["class_type"] == "LoadImage" for node in nodes.values()), "референс не загружается"


def test_no_invented_vram_or_timing_numbers_in_the_bench():
    """Требования к видеопамяти и время — предмет замера, а не содержимое файлов."""
    for path in SPIKE.rglob("*"):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        if path.name == "README.md" and path.parent == SPIKE:
            assert "не измерено и не угадано" in text
            continue
        assert not re.search(r"\d+(?:[.,]\d+)?\s*(?:ГБ|GB|гб)\s*(?:VRAM|видеопамяти)", text), path
        assert not re.search(r"(?:занимает|требует|нужно)\s+\d+(?:[.,]\d+)?\s*(?:ГБ|GB)", text), path


def test_bench_readme_lists_every_candidate_and_measurement():
    text = (SPIKE / "README.md").read_text(encoding="utf-8")
    for workflow, title in CANDIDATES.items():
        assert title in text and workflow in text
    for item in ("nvidia-smi", "object_info", "треугольников", "чёрные", "GTX 1660 Ti 6 ГБ"):
        assert item.lower() in text.lower(), item
    assert "F3.4" in text and "владелец" in text


def test_results_table_has_a_row_per_run_and_a_column_per_criterion():
    text = (SPIKE / "RESULTS.md").read_text(encoding="utf-8")
    for title in CANDIDATES.values():
        short = title.replace(" (mini)", " mini")
        assert text.count("| " + short + " |") == 6, short
    header = next(line for line in text.splitlines() if "узнаваемость" in line)
    for _, title in CRITERIA:
        assert title in header, title
    for column in ("Время, с", "Пик VRAM, МБ", "Ошибки / OOM", "Треугольников", "Скриншоты 4 ракурсов"):
        assert column in text, column


def test_three_references_repeat_the_owner_pony_settings():
    data = json.loads((SPIKE / "references" / "prompts.json").read_text(encoding="utf-8"))
    assert data["prefix"] == PONY_PREFIX
    assert PONY_NEGATIVE.split(", watermark")[0] in data["negative"]
    assert len(data["references"]) == 3
    assert {item["id"] for item in data["references"]} == {"ref-human-traveller", "ref-robot", "ref-fox"}
    for item in ("front view", "white background", "T-pose"):
        assert item in data["common"], item
    assert data["settings"]["preset"] == "pony-v6-xl"
    assert any("белый фон" in line for line in data["checklist"])
