"""Контракты 3D Studio: варианты, оценки и подготовка товаров."""

import pytest

from agentos.scene_studio import candidate_jobs, shade_color
from tests.test_panel_media import HEADERS, project
from tests.test_panel_media import panel as scene_panel  # noqa: F401 — используется pytest


def configure(request, tmp_path, monkeypatch):
    app, client = request.getfixturevalue("scene_panel")()
    root = project(app, tmp_path)
    worker = app.state.worker
    monkeypatch.setattr(worker.media.managed, "root", lambda _: root)
    monkeypatch.setattr("agentos.panel_media.installed_roles", lambda _: {"fast": True, "coder": True})
    monkeypatch.setattr("agentos.panel_media.scene_image_available", lambda: True)
    monkeypatch.setattr("agentos.panel_media.docker_image_available", lambda _: True)
    with worker.store.connection() as db:
        db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)",
                   ("other", "Другой", r"D:\other", str(root), "mirror", "confidential", "now"))
    return worker, client


def result(worker, task_id, filename="model.glb"):
    (worker.media.workspace(task_id).root / filename).write_bytes(b"fixture")
    (worker.media.workspace(task_id).root / "scene-report.json").write_text('{"quality":{"status":"not_assessed"}}')
    worker.media.event(task_id, "media_result", {"status": "done", "backend": "blender",
                      "files": [filename, "scene-report.json"], "quality": {"status": "not_assessed"}})
    with worker.store.connection() as db:
        db.execute("UPDATE tasks SET status='done' WHERE id=?", (task_id,))


def post(client, route, **data):
    return client.post(route, json=data, headers=HEADERS)


def test_candidates_have_project_scope_seeds_and_one_model(request, tmp_path, monkeypatch):
    worker, client = configure(request, tmp_path, monkeypatch)
    response = post(client, "/scene/tasks", backend="blender", asset="prop", prompt="oak tree",
                    project_id="project", prop_engine="legacy", variants=4, asset_style="mid")
    assert response.status_code == 201, response.text
    ids = response.json()["ids"]
    assert len(set(ids)) == 4
    statuses = [worker.media.scene_status(task) for task in ids]
    assert {row["prop_engine"] for row in statuses} == {"legacy"}
    assert {row["asset_style"] for row in statuses} == {"mid"}
    assert len({row["version"]["model_id"] for row in statuses}) == 1
    assert [row["version"]["version"] for row in statuses] == [1, 2, 3, 4]
    group = statuses[0]["candidate"]["group"]
    rows = client.get(f"/scene/variants/{group}?project_id=project", headers=HEADERS).json()
    assert [row["id"] for row in rows] == ids and len({row["seed"] for row in rows}) == 4
    assert client.get(f"/scene/variants/{group}?project_id=other", headers=HEADERS).status_code == 404
    assert post(client, "/scene/tasks", backend="openscad", prompt="куб", project_id="project",
                variants=2).status_code == 422


def test_rating_export_archive_and_product(request, tmp_path, monkeypatch):
    worker, client = configure(request, tmp_path, monkeypatch)
    source = post(client, "/scene/tasks", backend="blender", prompt="персонаж", asset="character",
                  project_id="project").json()["id"]
    result(worker, source)
    endpoint = f"/scene/tasks/{source}"
    assert post(client, endpoint + "/rating", project_id="other", rating=5).status_code == 404
    assert post(client, endpoint + "/rating", project_id="project", rating=True).status_code == 422
    assert post(client, endpoint + "/rating", project_id="project", rating=6).status_code == 422
    assert post(client, endpoint + "/rating", project_id="project", rating=4).json()["rating"] == 4
    assert client.get(f"/tasks/{source}", headers=HEADERS).json()["media_result"]["quality"]["rating"] == 4
    assert client.get(f"/media/{source}/scene-report.json?project_id=project",
                      headers=HEADERS).json()["quality"]["rating"] == 4
    assert post(client, endpoint + "/product", project_id="other", action="figurine").status_code == 404
    assert post(client, endpoint + "/product", project_id="project", action="inspect").status_code == 422
    derivation = post(client, endpoint + "/product", project_id="project", action="figurine", height_mm=60)
    assert derivation.status_code == 201
    version = worker.media.scene_status(derivation.json()["id"])["version"]
    assert version["parent_task"] == source
    assert post(client, endpoint + "/archive?project_id=project").status_code == 200
    assert post(client, endpoint + "/rating", project_id="project", rating=5).status_code == 404
    assert post(client, endpoint + "/archive?project_id=project&archived=false").status_code == 200
    assert client.get(f"/tasks/{source}", headers=HEADERS).json()["media_result"]["quality"]["rating"] == 4


def test_scene_seed_changes_palette():
    variants = candidate_jobs("дерево", {}, None, 4)
    seeds = [job[2]["asset_seed"] for job in variants]
    assert len(set(seeds)) == 4
    assert shade_color("#345678", 28) != shade_color("#345678", 29)


@pytest.mark.parametrize("value", [0, 5, "2"])
def test_candidate_count_must_be_bounded(request, tmp_path, monkeypatch, value):
    _worker, client = configure(request, tmp_path, monkeypatch)
    assert post(client, "/scene/tasks", backend="blender", asset="prop", prompt="oak", project_id="project",
                variants=value).status_code == 422


def test_project_publishes_current_3d_export_names(request, tmp_path, monkeypatch):
    worker, client = configure(request, tmp_path, monkeypatch)
    source = post(client, "/scene/tasks", backend="blender", prompt="дуб", asset="prop",
                  project_id="project").json()["id"]
    task = worker.store.task(source)
    files = ["model.fbx", "back.png", "lod1.glb", "lod2.fbx", "model.3mf", "print-report.json"]
    for name in files:
        (worker.media.workspace(source).root / name).write_bytes(name.encode())
    worker.media.publish(task, {"files": files}, r"D:\fixture")
    assert {name: worker.media.read_artifact(source, name, 100) for name in files} == {
        name: name.encode() for name in files
    }
