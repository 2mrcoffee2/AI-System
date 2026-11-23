"""Публикация и физическая корзина с подставными провайдером и часами."""

import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from agentos.image_trash import RETENTION
from agentos.paths import ProjectPathMissing
from tests.test_image_trash import make_frame
from tests.test_panel_media import HEADERS, TestAdapter, bitmap, finish, project
from tests.test_panel_media import panel as base_panel

image_panel = base_panel


def test_managed_image_moves_and_recovers_after_restart(image_panel, tmp_path, monkeypatch):
    app, client = image_panel()
    root = project(app, tmp_path)
    worker = app.state.worker
    managed = worker.media.managed
    trash = worker.media.trash
    monkeypatch.setattr(managed, "root", lambda _: root)
    now = [datetime(2026, 1, 1, tzinfo=UTC)]
    trash.now = lambda: now[0]
    start = client.get("/images/trash?project_id=project", headers=HEADERS)
    assert start.status_code == 200 and start.json() == []
    bin_dir = root / "img" / "trash"
    assert bin_dir.is_dir()
    task, internal = make_frame(worker, 1, project_id="project", series_index=0)
    data = internal.read_bytes()
    managed.publish(task, r"D:\test", "image.png", data)
    entry = managed.entry(task, "image.png")
    filename = entry["filename"]
    active = root / "img" / filename
    deleted = bin_dir / filename
    assert active.read_bytes() == data

    move = managed.move

    def crash_after_move(*args, **kwargs):
        move(*args, **kwargs)
        raise OSError("Тестовый сбой между move и commit")

    with monkeypatch.context() as patch:
        patch.setattr(managed, "move", crash_after_move)
        assert client.delete(f"/media/{task}/image.png", headers=HEADERS).status_code == 409
    assert not active.exists() and deleted.is_file()
    with worker.store.connection() as db:
        assert db.execute("SELECT phase FROM image_trash").fetchone()[0] == "move"

    assert trash.purge() == 0  # то же восстановление выполняет запуск панели
    assert client.get("/images/trash?project_id=project", headers=HEADERS).json()[0]["id"] == task
    active.write_bytes(b"personal file")
    now[0] += RETENTION - timedelta(seconds=1)
    assert client.post(f"/images/trash/{task}/restore", headers=HEADERS).status_code == 200
    created_name = managed.entry(task, "image.png")["filename"]
    restored = root / "img" / created_name
    assert active.read_bytes() == b"personal file"
    assert restored.read_bytes() == data and not deleted.exists()
    assert client.get(f"/tasks/{task}", headers=HEADERS).json()["series"]["seed"] == 1

    assert client.delete(f"/media/{task}/image.png", headers=HEADERS).status_code == 200
    deleted_again = bin_dir / created_name
    personal = bin_dir / "личный.png"
    personal.write_bytes(bitmap())
    now[0] += RETENTION
    assert client.post(f"/images/trash/{task}/restore", headers=HEADERS).status_code == 409
    with monkeypatch.context() as patch:
        def offline(_):
            raise ProjectPathMissing()
        patch.setattr(managed, "root", offline)
        assert trash.purge() == 0
    assert deleted_again.is_file()
    with TestClient(app) as restarted:
        assert restarted.get("/images/trash?project_id=project", headers=HEADERS).json() == []
        assert not deleted_again.exists() and not internal.exists()
        assert active.is_file() and personal.is_file() and trash.purge() == 0


def test_retry_windows_output_uses_existing_result_without_generation(image_panel, tmp_path, monkeypatch):
    adapter = TestAdapter()
    app, client = image_panel({"local": adapter})
    root = project(app, tmp_path)
    worker = app.state.worker
    monkeypatch.setattr(worker.media, "unload_ollama", list)
    def disk_missing(_):
        raise ProjectPathMissing()
    monkeypatch.setattr(worker.media.managed, "root", disk_missing)
    answer = client.post("/images/generate", headers=HEADERS, json={
        "project_id": "project", "provider": "local", "prompt": "red mug",
    })
    assert answer.status_code == 201
    task = answer.json()["id"]
    detail = finish(app, client, task)
    assert detail["status"] == "failed"
    assert detail["media_save"]["error"] and detail["image_failure"]["code"] == "image_save"
    assert detail["current_action"]["stage"] == "save_result"
    monkeypatch.setattr(worker.media.managed, "root", lambda _: root)
    result = client.post(f"/media/{task}/publish", headers=HEADERS)
    assert result.status_code == 200
    assert client.get(f"/tasks/{task}", headers=HEADERS).json()["status"] == "done"
    assert len(adapter.calls) == 1
    entry = worker.media.managed.entry(task, "image.png")
    assert hashlib.sha256((root / "img" / entry["filename"]).read_bytes()).hexdigest() == entry["digest"]


def test_publication_ignores_user_file_collision(image_panel, tmp_path, monkeypatch):
    app, _ = image_panel()
    root = project(app, tmp_path)
    worker = app.state.worker
    managed = worker.media.managed
    monkeypatch.setattr(managed, "root", lambda _: root)
    task, _ = make_frame(worker, 1, project_id="project")
    (root / "img").mkdir()
    name = f"agentos-{task}-{'a' * 12}-image.png"
    monkeypatch.setattr(managed, "name", lambda *_: name)
    existing = root / "img" / name
    existing.write_bytes(b"personal")
    with pytest.raises(FileExistsError):
        managed.publish(task, r"D:\test", "image.png", bitmap())
    assert existing.read_bytes() == b"personal"
    assert not list((root / "img").glob(".*.part"))


def test_static_keeps_process_build_until_restart(image_panel, tmp_path, monkeypatch):
    import agentos.panel as panel_module

    static = tmp_path / "static"
    static.mkdir()
    script = static / "release.js"
    script.write_text("const release = 1;", encoding="utf-8")
    monkeypatch.setattr(panel_module, "STATIC_DIR", static)
    app, _ = image_panel()
    with TestClient(app) as client:
        before = client.get("/static/release.js", headers=HEADERS)
        script.write_text("const release = 2;", encoding="utf-8")
        same = client.get("/static/release.js", headers=HEADERS)
        assert before.content == same.content and before.headers["etag"] == same.headers["etag"]
    with TestClient(app) as client:
        later = client.get("/static/release.js", headers=HEADERS)
        assert later.content != before.content and later.headers["etag"] != before.headers["etag"]
