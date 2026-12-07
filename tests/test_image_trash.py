"""Жизненный цикл результата PNG с управляемыми UTC-часами."""

import os
from datetime import UTC, datetime, timedelta
from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image

from agentos.core.image_trash import RETENTION, ImageTrash
from tests.test_panel_media import HEADERS, bitmap, project
from tests.test_panel_media import panel as base_panel

image_panel = base_panel

INITIAL = datetime(2026, 1, 1, 12, tzinfo=UTC)


def make_frame(worker, seed, *, project_id=None, series_index=None):
    job = {"provider": "local", "options": {"seed": seed}}
    if series_index is not None:
        job.update(series_id="sample-series", series_index=series_index, series_size=2)
    task = worker.enqueue("Маяк", "", project_id, "image", job)
    worker.store.transition(task, "running")
    worker.store.transition(task, "done")
    worker.media.event(task, "media_result", {
        "status": "done", "files": ["image.png"], "provider": "local", "parameters": {"seed": seed},
    })
    folder = worker.media.workspace(task).root
    original = folder / "image.png"
    original.write_bytes(bitmap())
    return task, original


def test_trash_restores_project_series_and_identical_bytes(image_panel, tmp_path, monkeypatch):
    app, client = image_panel()
    root = project(app, tmp_path)
    monkeypatch.setattr(app.state.worker.media.managed, 'root', lambda _: root)
    worker = app.state.worker
    clock = [INITIAL]
    worker.media.trash.now = lambda: clock[0]
    task, original = make_frame(worker, 10, project_id="project", series_index=0)
    neighbor, adjacent = make_frame(worker, 11, project_id="project", series_index=1)
    legacy, missing = make_frame(worker, 12, project_id="project")
    missing.unlink()
    gallery = "/images/gallery?project_id=project"
    trash = "/images/trash?project_id=project"
    resource = f"/media/{task}/image.png"
    restore = f"/images/trash/{task}/restore"

    def get(path):
        return client.get(path, headers=HEADERS)

    def active():
        return {item["id"] for item in get(gallery).json()}

    original_bytes = get(resource).content
    assert active() == {task, neighbor}
    assert get(f"/tasks/{legacy}").json()["status"] == "done"
    before = get(f"/tasks/{task}").json()
    assert client.delete(resource, headers=HEADERS).status_code == 200
    assert get(resource).status_code == 404
    assert get(f"/media/{task}/export.png").status_code == 404
    assert get(f"/media/{task}/parameters.json").status_code == 404
    assert original.read_bytes() == original_bytes and adjacent.is_file()
    assert active() == {neighbor}
    assert get("/images/trash").json() == []
    row, = get(trash).json()
    assert row["id"] == task and datetime.fromisoformat(row["deleted_at"]) == INITIAL
    assert (row["project_id"], row["original_name"], row["seed"], row["series_id"]) == (
        "project", worker.media.managed.entry(task, "image.png")["filename"], 10, "sample-series",
    )
    assert datetime.fromisoformat(row["expires_at"]) == INITIAL + RETENTION
    preview = get(f"/images/trash/{task}/thumbnail")
    assert preview.status_code == 200
    with Image.open(BytesIO(preview.content)) as picture:
        assert picture.format == "PNG"
    clock[0] += RETENTION - timedelta(seconds=1)
    assert client.delete(resource, headers=HEADERS).status_code == 200
    assert get(trash).json() == [row]  # повторный DELETE срока не меняет
    assert client.post(restore, headers=HEADERS).status_code == 200
    assert client.post(restore, headers=HEADERS).status_code == 200
    assert active() == {task, neighbor}
    assert get(resource).content == original_bytes
    after = get(f"/tasks/{task}").json()
    assert after["media_result"] == before["media_result"] and after["series"] == before["series"]
    assert client.delete(resource, headers=HEADERS).status_code == 200
    assert datetime.fromisoformat(get(trash).json()[0]["deleted_at"]) == clock[0]
    clock[0] += RETENTION
    assert client.post(restore, headers=HEADERS).status_code == 409
    assert get(trash).json() == []
    assert worker.media.trash.purge() == 1 and worker.media.trash.purge() == 0
    assert not original.exists() and adjacent.exists()
    assert get(resource).status_code == 404 and get(f"/tasks/{task}").json()["status"] == "done"


def test_startup_purges_after_downtime_and_preserves_active_links(image_panel):
    app, _ = image_panel()
    worker = app.state.worker
    task, original = make_frame(worker, 1)
    other, active = make_frame(worker, 2)
    active.unlink()
    os.link(original, active)
    thumbnail = original.with_name("thumbnail.png")
    reference = original.with_name("reference.png")
    for path in (thumbnail, reference):
        path.write_bytes(bitmap())
    first_process = ImageTrash(worker.store, worker.data_dir, now=lambda: INITIAL)
    first_process.put(task)
    worker.media.trash.now = lambda: INITIAL + timedelta(days=40)
    with TestClient(app) as client:
        response = client.get("/images/gallery", headers=HEADERS)
        assert response.status_code == 200 and [row["id"] for row in response.json()] == [other]
        assert not original.exists() and not thumbnail.exists()
        assert reference.is_file() and active.is_file()
        assert worker.media.trash.purge() == 0


def test_purge_retries_partial_unlink_and_refuses_symlink_at_boundary(image_panel, monkeypatch, tmp_path):
    app, _ = image_panel()
    worker = app.state.worker
    task, original = make_frame(worker, 1)
    worker.media.trash.now = lambda: INITIAL
    worker.media.trash.put(task)
    derived = original.with_name("export.png")
    derived.write_bytes(bitmap())
    real_unlink = os.unlink

    def fail_derived(name, **kwargs):
        if name == "export.png":
            raise PermissionError("Ошибка тестовой операции записи")
        real_unlink(name, **kwargs)

    worker.media.trash.now = lambda: INITIAL + RETENTION
    with monkeypatch.context() as patch:
        patch.setattr(os, "unlink", fail_derived)
        assert worker.media.trash.purge() == 0
    assert not original.exists() and derived.exists()
    with worker.store.connection() as db:
        assert db.execute("SELECT COUNT(*) FROM image_trash").fetchone()[0] == 1

    real_unlink(derived)
    outside = tmp_path / "user.png"
    outside.write_bytes(bitmap())
    derived.symlink_to(outside)
    assert worker.media.trash.purge() == 0 and outside.is_file()
    real_unlink(derived)
    assert worker.media.trash.purge() == 1 and worker.media.trash.purge() == 0
    assert outside.is_file()


def test_missing_file_cannot_be_restored(image_panel):
    app, client = image_panel()
    worker = app.state.worker
    task, original = make_frame(worker, 1)
    worker.media.trash.put(task)
    original.unlink()
    assert client.get("/images/trash", headers=HEADERS).json() == []
    assert client.post(f"/images/trash/{task}/restore", headers=HEADERS).status_code == 409


def test_service_cleans_at_periodic_tick(image_panel):
    app, _ = image_panel()
    worker = app.state.worker
    task, original = make_frame(worker, 1)
    worker.media.trash.now = lambda: INITIAL
    worker.media.trash.put(task)
    worker.media.trash.now = lambda: INITIAL + RETENTION
    ticks = iter((False, True))

    class Stop:
        def wait(self, interval):
            assert interval > 0
            return next(ticks)

    worker.media.trash.maintain(Stop())
    assert not original.exists()
