"""Проверки видеоочереди и проектных границ панели."""

import base64
import json
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from agentos.core.config import Config
from agentos.core.state import Store
from agentos.panel.panel import create_app

HOST = {"Host": "localhost"}
AUTH = {**HOST, "Authorization": "Bearer video-test"}
INPUT = {"profile": "wan-vertical-short", "text": "A quiet morning.", "prompt": "Clay cups", "seed": 1}


def setup(tmp_path, monkeypatch):
    cfg = Config.model_validate({"roles": {"coder": {"model": "test"}}})
    app = create_app(type("Router", (), {"cfg": cfg})(), tmp_path / "data", token="video-test")
    worker = app.state.worker
    with worker.store.connection() as db:
        for project in ("one", "two"):
            db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)",
                       (project, project, rf"D:\video\{project}", str(tmp_path), "direct", "confidential", "now"))
    monkeypatch.setattr(worker.video, "capabilities", lambda _: {"storage": {"status": "ready", "message": "Готово"}})
    return worker, TestClient(app)


def test_batch_is_validated_before_enqueue_and_cancelled_by_project(tmp_path, monkeypatch):
    worker, client = setup(tmp_path, monkeypatch)
    path = "/video/batches"
    body = {"project_id": "one", "jobs": [INPUT, INPUT]}
    assert client.post(path, json=body, headers=HOST).status_code == 401
    assert client.post(path, json={**body, "jobs": [INPUT, {**INPUT, "graph": {}}]}, headers=AUTH).status_code == 422
    assert client.post(path, json={**body, "jobs": [INPUT] * 11}, headers=AUTH).status_code == 422
    assert client.get("/tasks?kind=video&project_id=one", headers=AUTH).json() == []
    response = client.post(path, json=body, headers=AUTH)
    assert response.status_code == 201
    first, second = response.json()["ids"]
    assert first != second
    assert client.get(f"/tasks/{first}?project_id=one", headers=AUTH).json()["video"]["batch_id"] == response.json()["batch_id"]
    for tail in ("", "/events", "/journal"):
        assert client.get(f"/tasks/{first}{tail}?project_id=two", headers=AUTH).status_code == 404
    assert client.post(f"/tasks/{first}/cancel?project_id=two", headers=AUTH).status_code == 404
    assert client.post(f"/tasks/{first}/cancel?project_id=one", headers=AUTH).json() == {"ok": True}
    assert worker.store.task(first)["status"] == "cancelled"
    assert worker.store.task(second)["status"] == "queued"
    assert client.get("/video/gallery?project_id=two", headers=AUTH).json() == {"items": []}
    assert client.post("/video/tasks", json={**INPUT, "project_id": "absent"}, headers=AUTH).status_code == 404
    assert client.post("/video/tasks", json={**INPUT, "project_id": "one", "seed": True}, headers=AUTH).status_code == 422


def test_published_mp4_range_download_and_project_isolation(tmp_path, monkeypatch):
    worker, client = setup(tmp_path, monkeypatch)
    payload = b"videobytes"
    task = client.post("/video/tasks", json={**INPUT, "project_id": "one"}, headers=AUTH).json()["id"]
    monkeypatch.setattr(worker.video.managed, "root", lambda _: tmp_path)
    worker.video.managed.publish(task, r"D:\video\one", "video.mp4", payload)
    worker.media.event(task, "video_result", {"artifacts": {"video": {"name": "video.mp4"}}})
    worker.store.transition(task, "running")
    worker.store.transition(task, "done")
    path = f"/video/tasks/{task}/files/video.mp4"
    assert client.get(path + "?project_id=one", headers=HOST).status_code == 401
    assert client.get(path + "?project_id=two", headers=AUTH).status_code == 404
    full = client.get(path + "?project_id=one&download=true", headers=AUTH)
    assert full.content == payload
    assert full.headers["Content-Disposition"] == 'attachment; filename="video.mp4"'
    partial = client.get(path + "?project_id=one", headers={**AUTH, "Range": "bytes=1-3"})
    assert partial.status_code == 206 and partial.content == payload[1:4]
    assert partial.headers["Content-Range"] == f"bytes 1-3/{len(payload)}"
    invalid = client.get(path + "?project_id=one", headers={**AUTH, "Range": "bytes=99-"})
    assert invalid.status_code == 416 and invalid.headers["Content-Range"] == f"bytes */{len(payload)}"
    assert client.get(path.replace("video.mp4", "manifest.json") + "?project_id=one", headers=AUTH).status_code == 404
    assert client.get("/video/gallery?project_id=one", headers=AUTH).json()["items"][0]["id"] == task
    old_result = client.get(f"/tasks/{task}?project_id=one", headers=AUTH).json()["video"]
    assert old_result["speech"]["voice"] == "af_heart"
    assert old_result["speech"]["license"] == "Apache-2.0"


def test_interruption_preserves_wan_identifier_and_does_not_requeue(tmp_path, monkeypatch):
    worker, client = setup(tmp_path, monkeypatch)
    identifier = str(uuid4())
    task = worker.enqueue("scene", "", "one", "video", {"batch_id": None})
    worker.store.transition(task, "running")
    worker.media.event(task, "video_progress", {"stage": "wan", "progress": None})
    worker.media.event(task, "comfy_submission", {"prompt_id": identifier})
    worker.store.interrupt(task, expected={"running"})
    worker.start()
    try:
        result = client.get(f"/tasks/{task}?project_id=one", headers=AUTH).json()
        assert result["status"] == "interrupted"
        assert result["video"]["prompt_id"] == identifier
        assert result["video"]["error"]["code"] == "interrupted"
        assert result["video"]["stage"] == "wan"
        worker.media.event(task, "recovery", {"status": "cancelled"})
        worker.store.transition(task, "cancelled")
        result = client.get(f"/tasks/{task}?project_id=one", headers=AUTH).json()
        assert result["video"]["error"]["code"] == "cancel_unconfirmed"
    finally:
        worker.stop()


def test_draft_profile_and_english_voice_validation(tmp_path, monkeypatch):
    _, client = setup(tmp_path, monkeypatch)
    caps = client.get("/video/capabilities?project_id=one", headers=AUTH).json()
    draft = next(p for p in caps["profiles"] if p["id"] == "wan-vertical-draft")
    assert (draft["frames"], draft["steps"], draft["export_width"], draft["export_height"]) == (17, 8, 1080, 1920)
    body = {**INPUT, "project_id": "one", "profile": draft["id"]}
    rejected = client.post("/video/tasks", json={**body, "text": "Доброе утро"}, headers=AUTH)
    assert rejected.status_code == 422 and "af_heart" in rejected.text
    assert client.get("/tasks?kind=video&project_id=one", headers=AUTH).json() == []
    assert client.post("/video/tasks", json=body, headers=AUTH).status_code == 201


def test_audio_and_subtitles_are_published_for_each_task(tmp_path, monkeypatch):
    worker, client = setup(tmp_path, monkeypatch)
    media = worker.video.managed
    monkeypatch.setattr(media, "root", lambda _: tmp_path)
    files = {"voice.wav": ("audio/wav", b"voice"), "subtitles.srt": ("application/x-subrip", b"captions")}
    ids = []
    for _ in range(2):
        task = client.post("/video/tasks", json={**INPUT, "project_id": "one"}, headers=AUTH).json()["id"]
        worker.store.transition(task, "running")
        worker.media.event(task, "video_result", {"artifacts": {
            name: {"name": name} for name in files
        }})
        worker.store.transition(task, "done")
        ids.append(task)
        for name, (mime, data) in files.items():
            media.publish(task, r"D:\video\one", name, data)
            response = client.get(f"/video/tasks/{task}/files/{name}?project_id=one", headers=AUTH)
            assert (response.status_code, response.headers["Content-Type"], response.content) == (200, mime, data)
    for name in files:
        assert media.entry(ids[0], name)["filename"] != media.entry(ids[1], name)["filename"]


@pytest.mark.parametrize("prompt", ["Красная лодка на волнах", "A red boat on the waves by озеро."])
@pytest.mark.parametrize(("language", "text", "voice"), [
    ("ru", "Ёж идёт домой. В 7 ч. зажгли свет.", "ru_ekaterina"),
    ("en", "Meet Оля at 7, please!", "af_heart"),
])
def test_scene_language_is_independent_of_voice(tmp_path, monkeypatch, prompt, language, text, voice):
    worker, client = setup(tmp_path, monkeypatch)
    response = client.post("/video/tasks", json={
        **INPUT, "project_id": "one", "prompt": prompt, "speech_language": language, "text": text,
    }, headers=AUTH)
    assert response.status_code == 201
    task_id = response.json()["id"]
    result = client.get(f"/tasks/{task_id}?project_id=one", headers=AUTH).json()
    assert worker.store.task(task_id)["request"] == prompt
    assert result["video"]["speech"]["language"] == language
    assert result["video"]["speech"]["voice"] == voice


@pytest.mark.parametrize(("provider", "missing", "available"), [
    ("silero", "ru", "en"), ("kokoro", "en", "ru"),
])
def test_missing_tts_only_blocks_its_language(tmp_path, monkeypatch, provider, missing, available):
    worker, client = setup(tmp_path, monkeypatch)
    monkeypatch.setattr(worker.video, "capabilities", lambda _: {
        provider: {"status": "unavailable", "message": "Missing " + provider},
    })
    caps = client.get("/video/capabilities?project_id=one", headers=AUTH).json()
    assert not caps["speech"][missing]["ready"] and caps["speech"][available]["ready"]
    body = {**INPUT, "project_id": "one"}
    status = client.post("/video/tasks", json={**body, "speech_language": missing}, headers=AUTH)
    assert status.status_code == 503 and provider in status.json()["detail"]
    assert client.post("/video/tasks", json={**body, "speech_language": available}, headers=AUTH).status_code == 201
    assert client.post("/video/tasks", json={**body, "speech_language": "de"}, headers=AUTH).status_code == 422


def test_prepare_keeps_english_scene_and_uses_local_translation_for_russian(tmp_path, monkeypatch):
    from agentos.panel.panel_video import VideoInput

    worker, _ = setup(tmp_path, monkeypatch)
    worker.router.cfg.roles["fast"] = worker.router.cfg.roles["coder"]
    calls = []

    def chat(role, messages, **options):
        calls.append((role, messages[-1]["content"], options["keep_alive"]))
        return SimpleNamespace(content="A small red boat.")

    monkeypatch.setattr(worker.router, "chat", chat, raising=False)
    english = VideoInput.model_validate({**INPUT, "prompt": "Red boat by озеро."})
    russian = VideoInput.model_validate({**INPUT, "prompt": "Маленькая красная лодка."})
    assert worker.video.prepare_prompt(english, None)["wan"] == english.prompt
    assert worker.video.prepare_prompt(russian, None) == {
        "original": russian.prompt, "wan": "A small red boat.",
        "original_negative": "", "wan_negative": "", "translator": "test",
    }
    assert calls == [("fast", russian.prompt, 0)]


def test_historical_russian_keeps_legacy_voice(tmp_path, monkeypatch):
    worker, client = setup(tmp_path, monkeypatch)
    task_id = worker.enqueue("scene", "", "one", "video", {"input": {"speech_language": "ru"}})
    status = client.get(f"/tasks/{task_id}?project_id=one", headers=AUTH).json()["video"]
    assert status["speech"]["voice"] == "xenia" and status["mode"] == "t2v"


def test_russian_motion_translation_carries_scene_context(tmp_path, monkeypatch):
    from agentos.panel.panel_video import VideoInput

    worker, _ = setup(tmp_path, monkeypatch)
    worker.router.cfg.roles["fast"] = worker.router.cfg.roles["coder"]
    item = VideoInput.model_validate({**INPUT, "prompt": "A ceramic cup.", "motion": "Пар поднимается."})

    def translate(role, messages, **_):
        assert "Translate only motion" in messages[0]["content"]
        assert json.loads(messages[-1]["content"]) == {
            "scene_context": item.prompt, "motion": item.motion,
        }
        return SimpleNamespace(content="Steam rises.")

    monkeypatch.setattr(worker.router, "chat", translate, raising=False)
    prompt = worker.video.prepare_prompt(item, None)
    assert prompt["original_motion"] == item.motion
    assert prompt["sent"] == "A ceramic cup.\nSteam rises."


def test_i2v_snapshot_and_project_scope(tmp_path, monkeypatch):
    worker, client = setup(tmp_path, monkeypatch)
    body = {**INPUT, "project_id": "one", "motion": "The boat moves to the right."}
    png = BytesIO()
    Image.new("RGB", (32, 32), "blue").save(png, "PNG")
    body["first_frame"] = {"data": base64.b64encode(png.getvalue()).decode(), "mime": "image/png"}
    assert client.post("/video/tasks", json=body, headers=AUTH).status_code == 503
    assert client.post("/video/tasks", json={**INPUT, "project_id": "one"}, headers=AUTH).status_code == 201
    monkeypatch.setattr(worker.video, "capabilities", lambda _: {"i2v": {"status": "ready", "message": "Да"}})
    invalid = body | {"first_frame": {"path": "../secret.png"}}
    assert client.post("/video/tasks", json=invalid, headers=AUTH).status_code == 422
    mismatch = body | {"first_frame": body["first_frame"] | {"mime": "image/jpeg"}}
    assert client.post("/video/tasks", json=mismatch, headers=AUTH).status_code == 422
    created = client.post("/video/tasks", json=body, headers=AUTH)
    assert created.status_code == 201
    tid = created.json()["id"]
    assert client.get(f"/tasks/{tid}?project_id=two", headers=AUTH).status_code == 404
    status = client.get(f"/tasks/{tid}?project_id=one", headers=AUTH).json()["video"]
    assert status["mode"] == "i2v"
    with worker.store.connection() as db:
        options = json.loads(db.execute("SELECT options FROM panel_jobs WHERE task_id=?", (tid,)).fetchone()[0])
    assert options["input"]["motion"] == body["motion"]
    assert "first_frame" not in options["input"] and options["has_reference"]
    assert worker.video.first_frame(tid, options).startswith(b"\x89PNG")
    with worker.media.workspace(tid).open_file("reference.png", "wb") as stream:
        stream.write(b"tampered")
    from agentos.panel.panel_video import PipelineFailure
    with pytest.raises(PipelineFailure, match="отсутствует или изменился"):
        worker.video.first_frame(tid, options)


def test_series_window_restart_duplicate_and_resume(tmp_path, monkeypatch):
    worker, client = setup(tmp_path, monkeypatch)
    start = datetime.now(UTC) + timedelta(minutes=5)
    end = start + timedelta(seconds=25)
    window = {"zone": "UTC", "start": start.replace(tzinfo=None).isoformat(timespec="seconds"),
              "cutoff": end.replace(tzinfo=None).isoformat(timespec="seconds")}
    key = "a" * 32
    body = {"project_id": "one", "jobs": [INPUT] * 10, "window": window, "submission_id": key}
    created = client.post("/video/batches", json=body, headers=AUTH).json()
    assert len(created["ids"]) == 10
    assert client.post("/video/batches", json=body, headers=AUTH).json() == created
    assert client.post("/video/batches", json={**body, "jobs": [INPUT]}, headers=AUTH).status_code == 409
    detail = f"/video/batches/{key}?project_id=one"
    assert client.get(detail, headers=AUTH).json()["counts"]["scheduled"] == 10
    assert worker.store.claim_next(panel_only=True) is None
    first = worker.store.claim_next(panel_only=True, now=start)["id"]
    assert first == created["ids"][0]
    worker.media.event(first, "wan_dispatch", {"prefix": "test"})
    with worker.store.connection() as db:
        db.execute("UPDATE tasks SET owner_pid=NULL,owner_start=NULL WHERE id=?", (first,))
    restarted = Store(worker.store.path)
    assert restarted.recover(panel_only=True) == 1
    worker.video.recover()
    assert restarted.task(first)["status"] == "interrupted"
    assert worker.media.latest(first, "video_reconciliation")["external"] == "unknown"
    assert restarted.claim_next(panel_only=True, now=end) is None
    assert restarted.claim_next(panel_only=True, now=end + timedelta(hours=8)) is None
    monkeypatch.setattr(worker.store, "now", lambda: (end + timedelta(seconds=1)).isoformat())
    assert client.get(detail, headers=AUTH).json()["counts"]["deferred"] == 9
    unsafe = f"/video/batches/{key}/items/{first}/rerun?project_id=one"
    assert client.post(unsafe, json={}, headers=AUTH).status_code == 409
    resume = f"/video/batches/{key}/resume?project_id=one"
    result = client.post(resume, json={"revision": 1}, headers=AUTH).json()
    assert result["ids"] == created["ids"] and result["revision"] == 2
    assert result["closed_windows"][0]["deferred"] == 9
    assert result["closed_windows"][0]["zone"] == "UTC"
    assert client.post(resume, json={"revision": 1}, headers=AUTH).status_code == 409
    assert restarted.claim_next(panel_only=True, now=end)["id"] == created["ids"][1]


def test_series_retry_creates_one_attempt_with_same_snapshot(tmp_path, monkeypatch):
    worker, client = setup(tmp_path, monkeypatch)
    setup_response = client.post("/video/batches", json={"project_id": "one", "jobs": [INPUT]}, headers=AUTH).json()
    key, original = setup_response["batch_id"], setup_response["ids"][0]
    worker.store.transition(original, "running")
    worker.store.transition(original, "failed")
    worker.media.event(original, "video_error", {"code": "voice_too_long"})
    worker.video.series.retry_transient(worker.store.task(original))
    summary = f"/video/batches/{key}?project_id=one"
    assert client.get(summary, headers=AUTH).json()["ids"] == [original]
    worker.media.event(original, "video_error", {"code": "wan_unreachable"})
    worker.video.series.retry_transient(worker.store.task(original))
    worker.video.series.retry_transient(worker.store.task(original))
    result = client.get(summary, headers=AUTH).json()
    retry = result["ids"][0]
    assert retry != original and result["counts"]["retried"] == 1
    assert len(result["items"][0]["attempts"]) == 2
    with worker.store.connection() as db:
        options = [db.execute("SELECT options FROM panel_jobs WHERE task_id=?", (tid,)).fetchone()[0]
                   for tid in (retry, original)]
    assert options[0] == options[1]
    assert worker.store.claim_next(panel_only=True) is None
    assert worker.store.claim_next(panel_only=True, now=datetime.now(UTC) + timedelta(minutes=1))["id"] == retry
    worker.store.transition(retry, "failed")
    worker.media.event(retry, "video_error", {"code": "wan_unreachable"})
    worker.video.series.retry_transient(worker.store.task(retry))
    assert client.get(summary, headers=AUTH).json()["ids"] == [retry]


def test_interrupted_series_reconciles_known_comfy_job_without_submission(tmp_path, monkeypatch):
    worker, client = setup(tmp_path, monkeypatch)
    created = client.post("/video/batches", json={"project_id": "one", "jobs": [INPUT]}, headers=AUTH).json()
    tid = created["ids"][0]
    prompt_id = str(uuid4())
    assert worker.store.claim_next(panel_only=True)["id"] == tid
    worker.media.event(tid, "wan_dispatch", {})
    worker.media.event(tid, "comfy_submission", {"prompt_id": prompt_id})
    with worker.store.connection() as db:
        db.execute("UPDATE tasks SET owner_pid=NULL,owner_start=NULL WHERE id=?", (tid,))
    assert Store(worker.store.path).recover(panel_only=True) == 1
    completed = False
    calls = []

    def external(path, *, timeout):
        calls.append(path)
        data = {"queue_running": [[0, prompt_id]]}
        if path == f"/history/{prompt_id}":
            data = {prompt_id: {"status": {"completed": True}, "outputs": {"video": []}}} if completed else {}
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: data)

    transport = SimpleNamespace(client=lambda: nullcontext(SimpleNamespace(get=external)))
    monkeypatch.setattr(worker.video, "provider", lambda: SimpleNamespace(transport=transport))
    worker.video.recover()
    assert worker.media.latest(tid, "video_reconciliation")["external"] == "active"
    assert calls == [f"/history/{prompt_id}", "/queue"]
    path = f"/video/batches/{created['batch_id']}/items/{tid}"
    assert client.post(path + "/rerun?project_id=one", json={}, headers=AUTH).status_code == 409
    completed = True
    worker.video.recover()
    worker.video.recover()
    assert worker.media.latest(tid, "video_reconciliation")["external"] == "done"
    assert worker.store.task(tid)["status"] == "interrupted"
    assert calls[2:] == [f"/history/{prompt_id}"] * 2
    with worker.store.connection() as db:
        assert db.execute("SELECT count(*) FROM events WHERE task_id=? AND component='video_raw'", (tid,)).fetchone()[0] == 1


def test_cancel_series_leaves_unrelated_task_claimable(tmp_path, monkeypatch):
    worker, client = setup(tmp_path, monkeypatch)
    created = client.post("/video/batches", json={"project_id": "one", "jobs": [INPUT] * 3}, headers=AUTH).json()
    unrelated = client.post("/video/tasks", json={**INPUT, "project_id": "one"}, headers=AUTH).json()["id"]
    cancel = f"/video/batches/{created['batch_id']}/cancel?project_id=one"
    assert client.post(cancel, headers=AUTH).json()["counts"]["cancelled"] == 3
    assert worker.store.claim_next(panel_only=True)["id"] == unrelated


def test_decisions_csv_reports_language_and_review_per_attempt(tmp_path, monkeypatch):
    worker, client = setup(tmp_path, monkeypatch)
    media = worker.video.managed
    monkeypatch.setattr(media, "root", lambda _: tmp_path)
    created = client.post("/video/batches", json={"project_id": "one",
                          "jobs": [{**INPUT, "speech_language": "ru"}]}, headers=AUTH).json()
    batch_id, task = created["batch_id"], created["ids"][0]
    names = {"clip": "wan-clip.mp4", "video": "video.mp4", "voice": "voice.wav",
             "subtitles": "subtitles.srt", "manifest": "manifest.json"}
    worker.store.transition(task, "running")
    worker.media.event(task, "video_result", {"artifacts": {key: {"name": name} for key, name in names.items()}})
    worker.store.transition(task, "done")
    for name in names.values():
        media.publish(task, r"D:\video\one", name, b"data")
    review = client.post(f"/video/batches/{batch_id}/items/{task}/review?project_id=one",
                         json={"review": "approved"}, headers=AUTH)
    assert review.status_code == 200
    missing_project = client.get(f"/video/batches/{batch_id}/decisions.csv?project_id=two", headers=AUTH)
    assert missing_project.status_code == 404
    response = client.get(f"/video/batches/{batch_id}/decisions.csv?project_id=one", headers=AUTH)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["content-disposition"] == f'attachment; filename="video-decisions-{batch_id}.csv"'
    header, row = response.text.splitlines()
    assert header == "item,attempt,task_id,status,language,review,reviewed_at,request"
    assert row.startswith(f"1,1,{task},done,ru,approved,")
