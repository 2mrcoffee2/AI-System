"""Контракты 3D Studio: варианты, оценки и подготовка товаров."""

import pytest

from agentos.studios.scene.scene_studio import candidate_jobs, shade_color
from tests.test_panel_media import HEADERS, project
from tests.test_panel_media import panel as scene_panel  # noqa: F401 — используется pytest


def configure(request, tmp_path, monkeypatch):
    app, client = request.getfixturevalue("scene_panel")()
    root = project(app, tmp_path)
    worker = app.state.worker
    monkeypatch.setattr(worker.media.managed, "root", lambda _: root)
    monkeypatch.setattr("agentos.panel.routes_scene.installed_roles", lambda _: {"fast": True, "coder": True})
    monkeypatch.setattr("agentos.panel.routes_scene.scene_image_available", lambda: True)
    monkeypatch.setattr("agentos.panel.routes_scene.docker_image_available", lambda _: True)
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


def test_neural_rank_keeps_every_version_and_respects_provider_gate(request, tmp_path, monkeypatch):
    import base64
    import io

    from PIL import Image

    worker, client = configure(request, tmp_path, monkeypatch)
    buffer = io.BytesIO()
    Image.new("RGBA", (4, 4), (0, 0, 0, 0)).save(buffer, format="PNG")
    fields = {"prompt": "local test", "project_id": "project", "mime": "image/png",
              "reference": base64.b64encode(buffer.getvalue()).decode()}
    assert post(client, "/scene/neural/tasks", **fields).status_code == 503
    monkeypatch.setattr("agentos.panel.routes_scene.NEURAL_PROVIDERS.provider_state", lambda *_: ([], None, ""))
    response = post(client, "/scene/neural/tasks", **fields)
    assert response.status_code == 201
    ids = response.json()["ids"]
    assert len(ids) == 3
    candidates = [worker.media.scene_status(task)["candidate"] for task in ids]
    assert len({item["seed"] for item in candidates}) == 3
    assert len({worker.media.scene_status(task)["version"]["model_id"] for task in ids}) == 1
    for task, score in zip(ids, (1, 3, 2)):
        result(worker, task)
        payload = worker.media.result(task)
        worker.media.event(task, "media_result", payload | {"ranking": {"total": score}})
    url = "/scene/variants/" + candidates[0]["group"]
    assert [row["id"] for row in client.get(url + "?project_id=project", headers=HEADERS).json()] == [
        ids[1], ids[2], ids[0],
    ]
    assert client.get(url + "?project_id=other", headers=HEADERS).status_code == 404


def test_neural_score_uses_observed_checks():
    from agentos.studios.scene.neural_rank import neural_score

    report = {"finish": {"after": {"watertight": True, "shells": 1},
                         "rig_quality": {"status": "suspect"}, "anatomy": {"bilateral_fit": .5}},
              "critic": {"score": 5}, "fidelity": {"silhouette_iou": .25, "color_delta": None}}
    result = neural_score(report)
    assert result["total"] == 4.25
    assert result["checks"]["color"] is None
    assert neural_score({})["checks"]["critic"] is None


def test_neural_scene_prepares_assets_for_standard_viewer(request, tmp_path, monkeypatch):
    import json
    from threading import Event

    from PIL import Image

    worker, _client = configure(request, tmp_path, monkeypatch)
    task_id = worker.enqueue("Test", "", "project", "scene", {"backend": "blender"}, None)
    artifacts = worker.media.workspace(task_id)

    def generate(neural_request, work, _config, _gpu, **_kwargs):
        out = work / neural_request.request_id
        out.mkdir()
        (out / "finished.glb").write_bytes(b"glTF fixture")
        (out / "finished.blend").write_bytes(b"fixture")
        Image.new("RGB", (4, 4), "white").save(out / "front.png")
        assert neural_request.seed == 43
        return {"finish": {"after": {"watertight": True, "shells": 1}},
                "fidelity": {"silhouette_iou": .75}, "coverage": []}

    monkeypatch.setattr("agentos.panel.routes_scene.NEURAL_PROVIDERS.run", generate)
    monkeypatch.setattr(worker.media, "neural_review", lambda *_: {"status": "unavailable"})
    with (tmp_path / "input.png").open("wb") as stream:
        Image.new("RGB", (4, 4), "white").save(stream, format="PNG")
    reference = (tmp_path / "input.png").read_bytes()
    options = {"neural_provider": "step1x-3d", "asset_seed": 43, "rig": True}
    report = worker.media.scene(worker.store.task(task_id), options, reference, artifacts,
                                lambda *_: None, Event())
    assert report["status"] == "done" and report["ranking"]["total"] == 2.75
    assert report["quality"]["status"] == "not_assessed"
    assert "model.glb" in report["files"] and "scene-reference.png" in report["files"]
    with artifacts.open_file("scene-report.json") as stream:
        exported = json.load(stream)
    assert exported["validity"]["status"] == "passed"


def test_personal_scene_cannot_be_sold_or_prepared_through_api(request, tmp_path, monkeypatch):
    worker, client = configure(request, tmp_path, monkeypatch)
    task = worker.enqueue("Test", "", "project", "scene", {"backend": "blender"}, None)
    result(worker, task)
    worker.media.event(task, "media_result", worker.media.result(task) | {
        "commercial_ok": False, "profile": "personal", "license_reasons": ["Тестовое ограничение"],
    })
    url = f"/media/{task}/model.glb?project_id=project"
    assert client.get(url, headers=HEADERS).status_code == 200
    sale = client.get(url + "&purpose=sale", headers=HEADERS)
    assert sale.status_code == 403 and "Тестовое ограничение" in sale.json()["detail"]
    assert post(client, f"/media/{task}/publish?purpose=sale").status_code == 403
    assert client.get(url.replace("=project", "=other") + "&purpose=sale", headers=HEADERS).status_code == 404
    product = post(client, f"/scene/tasks/{task}/product", project_id="project", action="figurine")
    assert product.status_code == 403 and "Тестовое ограничение" in product.json()["detail"]
    rows = client.get("/tasks?kind=scene&project_id=project", headers=HEADERS).json()
    assert "Тестовое ограничение" in rows[0]["sale_restriction"]


def test_scene_detailed_rating_merges_into_report(request, tmp_path, monkeypatch):
    worker, client = configure(request, tmp_path, monkeypatch)
    source = post(client, "/scene/tasks", backend="blender", prompt="персонаж", asset="character",
                  project_id="project").json()["id"]
    result(worker, source)
    worker.media.event(source, "media_result", {"status":"done", "backend":"blender",
                       "files":["model.glb","scene-report.json"], "kit_review":{"overall": 2}})
    route = f"/scene/tasks/{source}/rating"
    criteria = {"face": 4, "hands": 3, "clothing": 4, "proportions": 3, "pose": 5}
    assert post(client, route, project_id="project", rating=4, criteria=criteria | {"face": True}).status_code == 422
    response = post(client, route, project_id="project", rating=4, criteria=criteria)
    assert response.status_code == 200, response.text
    assert response.json()["criteria"] == criteria and response.json()["critic_delta"] == 2
    exported = client.get(f"/media/{source}/scene-report.json?project_id=project", headers=HEADERS)
    assert exported.json()["quality"]["criteria"] == criteria
    assert post(client, route, project_id="project", rating=3).json()["criteria"] == criteria
