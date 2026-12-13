"""Грамматика ремонта частей и ручной переход из кандидатов."""

import pytest

from agentos.studios.scene.part_forge import (
    LIBRARY_DIR,
    approve,
    approved_parts,
    parse_generator,
)
from tests.test_panel_media import panel as forge_panel  # noqa: F401 — используется pytest

GOOD = "def generate():\n    return [('box',0,0,0,.10,.08,.07),('bevel',.005)]"


@pytest.mark.parametrize("source", [
    "import os\n" + GOOD,
    "def generate():\n    while True: pass",
    "def generate():\n    return [open('/tmp/x','w')]",
    "def generate():\n    return [('array', 9999, .05, 0, 0)]",
    "def generate():\n    return [('box',0,0,0,.1,.1,.1), ('array',3,__import__('os'),0,0)]",
])
def test_rejects_executable_or_unbounded_source(source):
    with pytest.raises((ValueError, TypeError)):
        parse_generator(source)


def test_candidate_requires_confirmation_and_verified_geometry(tmp_path):
    record = {"id": "forge-" + "1"*32, "recipe": parse_generator(GOOD), "project_id": "private",
              "geometry": {"valid": True}, "review": {"score": 5}}
    with pytest.raises(PermissionError):
        approve(record, False, tmp_path)
    with pytest.raises(ValueError):
        approve(record | {"review": {"score": 1}}, True, tmp_path)
    assert list(tmp_path.iterdir()) == []
    assert "project_id" not in approve(record, True, tmp_path)
    assert len(list(tmp_path.iterdir())) == 1


def test_anatomy_is_a_separate_slot_and_detected_in_russian():
    from agentos.studios.scene.character_kit import select_slots
    from agentos.studios.scene.character_sheet import CharacterSheet
    from agentos.studios.scene.scene_coverage import requested_features

    prompt = "гном с бородой, рогами и хвостом"
    sheet = select_slots(prompt, requested_features(prompt, [], None), CharacterSheet().model_dump())
    assert sheet.body.species == "dwarf"
    assert {part.id for part in sheet.anatomy} == {"beard", "horns", "tail"}
    assert sheet.accessories == []


def test_forge_approval_api_is_project_scoped(tmp_path, request):
    import json

    from tests.test_panel_media import HEADERS, project

    app, client = request.getfixturevalue("forge_panel")()
    project(app, tmp_path)
    candidate_id = "forge-" + "2"*32
    data = app.state.worker.data_dir / "part-forge" / candidate_id
    data.mkdir(parents=True)
    (data / "candidate.json").write_text(json.dumps({"id": candidate_id, "project_id": "project",
        "recipe": parse_generator(GOOD), "geometry": {"valid": True}, "review": {"score": 5}}))
    route = f"/scene/forge/{candidate_id}/approve"
    assert client.post(route, json={"project_id": "project", "confirmed": False}, headers=HEADERS).status_code == 409
    assert client.post(route, json={"project_id": "project", "confirmed": "true"}, headers=HEADERS).status_code == 422
    assert client.post(route, json={"project_id": "unknown", "confirmed": True}, headers=HEADERS).status_code == 404
    assert client.post(route, json={"project_id": "project", "confirmed": True}, headers=HEADERS).status_code == 200
    # Д4: каталог одобренных деталей — рядом с кандидатами в данных владельца,
    # а не в assets/ репозитория и тем более не в префиксе установки.
    library = app.state.worker.data_dir / "part-forge" / LIBRARY_DIR
    assert [path.name for path in library.iterdir()] == [candidate_id + ".json"]


def test_without_a_library_there_are_no_generated_parts(tmp_path):
    """Каталог не задан или отсутствует — сборка идёт без одобренных деталей.

    Защита от регрессии P4/Д4: раньше каталог по умолчанию считался как
    `repo_file("assets", "kit", "parts", "generated")`, то есть вне репозитория
    указывал в `<sys.prefix>/assets/...` — туда же писал и допуск из панели.
    """
    assert approved_parts("шлем", ["шлем"]) == []
    assert approved_parts("шлем", ["шлем"], tmp_path / "нет-такого") == []
    record = {"id": "forge-" + "3"*32, "recipe": parse_generator(GOOD), "prompt": "шлем",
              "slot": "head", "project_id": "private", "geometry": {"valid": True},
              "review": {"score": 5}}
    approve(record, True, tmp_path / "library")
    assert [row["id"] for row in approved_parts("шлем", ["шлем"], tmp_path / "library")] == [record["id"]]
