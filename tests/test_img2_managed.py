"""Публикация и физическая корзина с подставными провайдером и часами."""

import hashlib
import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from agentos.core.image_trash import RETENTION
from agentos.core.paths import ProjectPathMissing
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
    assert detail["can_retry_save"]
    assert [row["id"] for row in client.get("/images/gallery?project_id=project", headers=HEADERS).json()] == [task]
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
    import agentos.panel.panel as panel_module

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


def test_restart_collects_committed_comfy_prompt_without_posting_again(image_panel, tmp_path, monkeypatch):
    import httpx

    from agentos.studios.image.comfyui import ComfyUIProvider

    app, client = image_panel()
    root = project(app, tmp_path)
    worker = app.state.worker
    monkeypatch.setattr(worker.media.managed, "root", lambda _: root)
    prompt_id = "76175ff4-3b80-4c3c-a7e8-71f621854a5a"
    prefix = "agentos_" + "a" * 24
    requests = []

    def render_service(request):
        requests.append((request.method, request.url.path))
        if request.url.path == f"/history/{prompt_id}":
            graph = {"8": {"class_type": "SaveImage", "inputs": {"filename_prefix": prefix}}}
            return httpx.Response(200, json={prompt_id: {
                "prompt": [1, prompt_id, graph],
                "status": {"completed": True, "status_str": "success"},
                "outputs": {"8": {"images": [{"filename": prefix + "_00001_.png", "type": "output"}]}},
            }})
        assert request.url.path == "/view"
        assert request.url.params["filename"] == prefix + "_00001_.png"
        return httpx.Response(200, content=bitmap(), headers={"Content-Type": "image/png"})

    worker.media.providers["comfyui"] = ComfyUIProvider(worker.router.cfg.comfyui,
                                                       transport=httpx.MockTransport(render_service))
    options = {"provider": "comfyui", "panel_generation": True, "windows_path": r"D:\test"}
    task = worker.enqueue("red mug", "", "project", "image", options)
    worker.store.transition(task, "running")
    with worker.store.connection() as db:
        db.execute("UPDATE tasks SET owner_pid=NULL,owner_start=NULL WHERE id=?", (task,))
    worker.media.event(task, "comfy_submission", {"prompt_id": prompt_id})
    orphan = worker.enqueue("old orphan", "", None, "image", options)
    worker.store.transition(orphan, "running")
    with worker.store.connection() as db:
        db.execute("UPDATE tasks SET owner_pid=NULL,owner_start=NULL WHERE id=?", (orphan,))

    assert finish(app, client, task)["status"] == "done"
    assert worker.store.task(orphan)["status"] == "interrupted"
    assert requests == [("GET", f"/history/{prompt_id}"), ("GET", "/view")]
    active = client.get("/images/gallery?project_id=project", headers=HEADERS).json()
    assert [item["id"] for item in active] == [task]
    entry = worker.media.managed.entry(task, "image.png")
    data = (root / "img" / entry["filename"]).read_bytes()
    assert client.get(f"/media/{task}/image.png", headers=HEADERS).content == data
    assert hashlib.sha256(data).hexdigest() == entry["digest"]


def test_restart_finishes_recorded_bytes_and_legacy_frame_without_duplicates(image_panel, tmp_path, monkeypatch):
    adapter = TestAdapter()
    app, client = image_panel({"local": adapter})
    root = project(app, tmp_path)
    worker = app.state.worker
    monkeypatch.setattr(worker.media.managed, "root", lambda _: root)
    legacy, _ = make_frame(worker, 1, project_id="project")
    task = worker.enqueue("законченный кадр", "", "project", "image",
                          {"provider": "local", "windows_path": r"D:\test"})
    worker.store.transition(task, "running")
    worker.media.workspace(task).root.joinpath("image.png").write_bytes(bitmap())
    result = {"status": "done", "files": ["image.png"]}
    worker.media.event(task, "media_result", result)
    worker.store.interrupt(task, expected={"running"})
    windows = root / "img"
    windows.mkdir()
    personal = windows / "personal.png"
    personal.write_bytes(bitmap())

    assert finish(app, client, task)["status"] == "done"
    assert not adapter.calls
    legacy_entry = worker.media.managed.entry(legacy, "image.png")
    assert legacy_entry and legacy_entry["ready"]
    entry = worker.media.managed.entry(task, "image.png")
    worker.media.workspace(task).root.joinpath("image.png").unlink()
    assert client.post(f"/media/{task}/publish", headers=HEADERS).status_code == 200
    assert worker.media.managed.entry(task, "image.png") == entry
    assert {item.name for item in windows.iterdir()} == {legacy_entry["filename"], entry["filename"], personal.name}
    legacy_file = windows / legacy_entry["filename"]
    legacy_file.unlink()
    with TestClient(app) as restarted:
        for _ in range(200):
            if legacy_file.is_file():
                break
            time.sleep(0.01)
        route = "/images/gallery?project_id=project"
        assert {row["id"] for row in restarted.get(route, headers=HEADERS).json()} == {task, legacy}
        assert worker.media.managed.entry(legacy, "image.png") == legacy_entry


def test_trash_retains_shared_path_until_last_reference(image_panel, monkeypatch, tmp_path):
    app, client = image_panel()
    root = project(app, tmp_path)
    worker = app.state.worker
    media = worker.media.managed
    trash = worker.media.trash
    monkeypatch.setattr(media, "root", lambda _: root)
    now = [datetime(2026, 1, 1, tzinfo=UTC)]
    trash.now = lambda: now[0]
    first, source = make_frame(worker, 1, project_id="project", series_index=0)
    second, _ = make_frame(worker, 1, project_id="project", series_index=1)
    media.publish(first, r"D:\test", "image.png", source.read_bytes())
    with worker.store.connection() as db:
        db.execute("""INSERT INTO managed_media
            SELECT ?,artifact,windows_path,folder,filename,digest,ready FROM managed_media WHERE task_id=?""",
                   (second, first))

    name = media.entry(first, "image.png")["filename"]
    original = root / "img" / name
    deleted = root / "img" / "trash" / name
    assert client.delete(f"/media/{first}/image.png", headers=HEADERS).status_code == 200
    assert original.is_file() and deleted.is_file()
    assert client.get(f"/media/{second}/image.png", headers=HEADERS).content == source.read_bytes()
    now[0] += timedelta(seconds=1)
    assert client.delete(f"/media/{second}/image.png", headers=HEADERS).status_code == 200
    assert not original.exists() and deleted.is_file()
    now[0] += RETENTION - timedelta(seconds=1)
    assert trash.purge() == 1 and deleted.is_file()
    assert client.get(f"/images/trash/{second}/thumbnail", headers=HEADERS).status_code == 200
    now[0] += timedelta(seconds=1)
    assert trash.purge() == 1 and not deleted.exists()
    assert trash.purge() == 0


def test_empty_failed_series_frames_stay_in_history_but_leave_gallery(image_panel):
    app, client = image_panel()
    worker = app.state.worker
    ready, _ = make_frame(worker, 1, series_index=0)
    failed = worker.enqueue("Отклонённый кадр", "", None, "image", {"options": {"seed": 2},
                            "series_id": "sample-series", "series_index": 1, "series_size": 2})
    worker.store.transition(failed, "running")
    assert {item["id"] for item in client.get("/images/gallery", headers=HEADERS).json()} == {ready, failed}
    worker.media.event(failed, "image_failure", {"code": "content_review", "message": "Проверка отклонила кадр"})
    worker.store.transition(failed, "failed")
    assert {item["id"] for item in client.get("/images/gallery", headers=HEADERS).json()} == {ready}
    assert client.get(f"/tasks/{failed}", headers=HEADERS).json()["image_failure"]["code"] == "content_review"
    assert client.get("/images/trash", headers=HEADERS).json() == []
