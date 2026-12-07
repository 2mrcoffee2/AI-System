"""T19.2: группировка очереди по модели, защита от голодания, keep_alive по ролям, прогрев."""

import json
from datetime import UTC, datetime, timedelta
from itertools import pairwise

import httpx

from agentos.core.config import Config
from agentos.core.router import Router
from agentos.core.state import Store, gpu_group, pick_candidate
from agentos.panel.model_planner import ModelPlanner

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)


def queue(store, items):
    """items: (kind, role, возраст в секундах); созданы в порядке списка."""
    ids = []
    for index, (kind, role, age) in enumerate(items):
        with store.connection() as db:
            task = store.insert_task(db, f"t{index}", "", None, kind)
            created = (NOW - timedelta(seconds=age) + timedelta(microseconds=index)).isoformat()
            db.execute("UPDATE tasks SET created=? WHERE id=?", (created, task))
            db.execute("INSERT INTO panel_jobs(task_id,role,verify,options) VALUES(?,?,?,?)", (task, role, "auto", "{}"))
        ids.append(task)
    return ids


def drain(store, prefer=None, max_wait=600):
    order, group = [], prefer
    while (row := store.claim_next(panel_only=True, prefer_group=group, max_wait_s=max_wait, now=NOW)) is not None:
        order.append(row["id"])
        group = gpu_group(row["kind"], row["job_role"])
        store.transition(row["id"], "done")
    return order


def switches(store, order):
    with store.connection() as db:
        groups = [gpu_group(*db.execute("SELECT kind, role FROM tasks JOIN panel_jobs ON task_id=id WHERE id=?",
                                        (task,)).fetchone()) for task in order]
    return sum(1 for left, right in pairwise(groups) if left != right)


def test_grouping_reduces_model_switches(tmp_path):
    items = [("code", role, 60 - index) for index, role in enumerate(["fast", "coder"] * 5)]
    fifo_store, grouped_store = Store(tmp_path / "a.sqlite"), Store(tmp_path / "b.sqlite")
    fifo = queue(fifo_store, items)
    assert drain(fifo_store, prefer=None, max_wait=-1) == fifo  # без группировки — строго по очереди
    queue(grouped_store, items)
    grouped = drain(grouped_store)
    assert switches(fifo_store, fifo) == 9 and switches(grouped_store, grouped) == 1


def test_starvation_guard_takes_oldest(tmp_path):
    store = Store(tmp_path / "s.sqlite")
    old, *_ = queue(store, [("code", "heavy", 700), ("code", "fast", 10), ("code", "fast", 5)])
    row = store.claim_next(panel_only=True, prefer_group="ollama:fast", max_wait_s=600, now=NOW)
    assert row["id"] == old


def test_image_and_scene_are_own_groups(tmp_path):
    store = Store(tmp_path / "g.sqlite")
    ids = queue(store, [("code", "fast", 30), ("image", "coder", 20), ("code", "coder", 10), ("image", "coder", 5)])
    row = store.claim_next(panel_only=True, prefer_group="comfyui", max_wait_s=600, now=NOW)
    assert row["id"] == ids[1]
    assert gpu_group("scene", "coder") == "scene" and gpu_group("chat", "fast") == "ollama:fast"
    assert pick_candidate([], "x", 600, NOW) is None


def test_keep_alive_per_role():
    cfg = Config.model_validate({"ollama": {"keep_alive": "10m"},
                                 "roles": {"fast": {"model": "f", "keep_alive": "30m"}, "heavy": {"model": "h", "keep_alive": "0"},
                                           "coder": {"model": "c"}}})
    bodies = []

    def handle(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "ok"}, "done": True})

    with httpx.Client(transport=httpx.MockTransport(handle), base_url="http://localhost:11434") as client:
        router = Router(cfg, client)
        for role in ("fast", "heavy", "coder"):
            router.chat(role, [{"role": "user", "content": "x"}])
    assert [body["keep_alive"] for body in bodies] == ["30m", "0", "10m"]


def planner(free, models, calls=None):
    cfg = Config.model_validate({"roles": {"coder": {"model": "big"}, "fast": {"model": "small", "keep_alive": "15m"}},
                                 "scheduling": {"prewarm": True, "prewarm_margin_mib": 512}})

    def handle(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": name, "size": size} for name, size in models.items()]})
        (calls if calls is not None else []).append(json.loads(request.content))
        return httpx.Response(200, json={})

    return ModelPlanner(cfg, transport=httpx.MockTransport(handle), free_vram=lambda: free)


def test_prewarm_only_when_memory_suffices():
    calls = []
    sizes = {"small": 2 * 2**30, "big": 18 * 2**30}
    assert planner(4000, sizes, calls).prewarm("fast") == (True, "свободно 4000 МиБ, модель 2048 МиБ")
    assert calls == [{"model": "small", "keep_alive": "15m"}]
    allowed, reason = planner(4000, sizes).prewarm("coder")
    assert not allowed and "мало видеопамяти" in reason
    assert not planner(None, sizes).decide("fast")[0]
    assert not planner(4000, {}).decide("fast")[0]
    off = planner(4000, sizes)
    off.cfg.scheduling.prewarm = False
    assert off.decide("fast") == (False, "прогрев выключен или роль неизвестна")


def test_equal_free_memory_does_not_prewarm():
    candidate = planner(2048, {"small": 2 * 2**30})
    candidate.cfg.scheduling.prewarm_margin_mib = 0
    assert not candidate.decide("fast")[0]


def test_prewarm_disabled_by_default():
    assert Config.model_validate({"roles": {"coder": {"model": "x"}}}).scheduling.prewarm is False
