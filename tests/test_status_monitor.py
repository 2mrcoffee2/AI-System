"""Проверки фоновой диагностики на подставных ответах и часах."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import httpx

from agentos.core.status_monitor import StatusMonitor


def test_confirmation_timeout_recovery_and_ttl():
    jobs, observations = [], []
    ticks = [0.]
    installed = {"state": "ok", "reason": "ready", "detail": "собран"}
    missing = {"state": "failed", "reason": "no_image", "detail": "не собран"}
    answers = iter([installed, None, None, None, missing, missing, installed])

    class Executor:
        def submit(self, run, group):
            jobs.append((run, group))

    def probe():
        ticks[0] += 0.01
        result = next(answers)
        if result is None:
            raise httpx.ReadTimeout("задержка")
        return {"image": result}

    def pause(delay):
        observations.append((delay, state()))
        ticks[0] += delay

    def state(force=False):
        return monitor.snapshot(force)["services"][0]

    def work(force=False):
        assert state(force)["pending"]
        run, group = jobs.pop(0)
        run(group)
        return state()

    monitor = StatusMonitor({"images": ({"image": "Образ"}, probe)}, lambda: "now",
                            ttl=60, clock=lambda: ticks[0], pause=pause, executor=Executor())
    assert work()["state"] == "ok"
    ticks[0] += 59
    assert state()["state"] == "ok" and not jobs
    ticks[0] += 2
    result = work()
    assert (result["state"], result["reason"], result["latency_ms"]) == ("unknown", "timeout", 10)
    assert result["last_known"] == {"state": "ok", "detail": "собран", "checked_at": "now"}
    assert [delay for delay, _ in observations] == [0.25, 0.5]
    assert all(row["state"] == "unknown" for _, row in observations)
    assert work(force=True)["state"] == "failed"
    assert observations[-1][1]["reason"] == "no_image_unconfirmed"
    assert work(force=True)["state"] == "ok"


def test_independent_checks_return_without_waiting_for_slow_service():
    started, release, fast = Event(), Event(), Event()
    ok = {"state": "ok", "reason": "ready", "detail": "работает"}

    def slow_probe():
        started.set()
        assert release.wait(5)
        return {"slow": ok}

    def fast_probe():
        fast.set()
        return {"fast": ok}

    with ThreadPoolExecutor(max_workers=2) as pool:
        probes = {"slow": ({"slow": "Медленная"}, slow_probe), "fast": ({"fast": "Быстрая"}, fast_probe)}
        monitor = StatusMonitor(probes, lambda: "now", executor=pool)
        try:
            assert all(row["pending"] for row in monitor.snapshot()["services"])
            assert started.wait(2) and fast.wait(2)
            assert monitor.snapshot()["services"][0]["pending"]
        finally:
            release.set()
