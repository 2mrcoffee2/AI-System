"""Публичная модель состояний и оценка кадра по журналу."""

from types import SimpleNamespace

from agentos.core.config import Config
from agentos.core.task_view import PUBLIC_STATES, frame_time, public_status
from agentos.panel.worker import PanelWorker


def test_public_state_remains_blocked_until_gpu_acquired():
    assert public_status("running", "gpu_wait") == "blocked"
    assert public_status("running", "generate") == "running"
    assert public_status("paused") == "blocked"
    assert public_status("completed") == "done"
    assert public_status("verify_failed") == "error"
    for state in PUBLIC_STATES:
        assert public_status(state) == state


def test_estimate_uses_finished_similar_frames(tmp_path):
    config = Config.model_validate({"roles": {"coder": {"model": "x"}}})
    worker = PanelWorker(SimpleNamespace(cfg=config), tmp_path)
    options = {"options": {"checkpoint": "model", "width": 832, "height": 1216}}
    old = worker.enqueue("Кадр", "", None, "image", options)
    current = worker.enqueue("Кадр", "", None, "image", options)
    worker.store.transition(old, "running")
    worker.store.transition(old, "done")
    with worker.store.connection() as db:
        for task, timestamp, component, payload in (
            (old, "2026-11-19T10:00:00", "stage", '{"stage":"generate"}'),
            (old, "2026-11-19T10:03:00", "media_result", "{}"),
            (current, worker.store.now(), "stage", '{"stage":"generate"}'),
        ):
            db.execute("INSERT INTO events(task_id,timestamp,component,payload) VALUES(?,?,?,?)",
                       (task, timestamp, component, payload))
    assert frame_time(worker.store, current) == {"total_s": 180, "remaining_s": 180, "samples": 1}
