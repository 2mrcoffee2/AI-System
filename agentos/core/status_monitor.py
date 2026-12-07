"""Фоновая проверка доступности с подтверждением отрицательных результатов."""

import subprocess
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from time import monotonic, sleep

import httpx

POOL = ThreadPoolExecutor(max_workers=12, thread_name_prefix="agentos-status")


def unknown(reason):
    return {"state": "unknown", "reason": reason, "detail": "проверяется"}


class StatusMonitor:
    def __init__(self, probes, now, ttl=60, *, clock=monotonic, pause=sleep, executor=POOL):
        self.probes, self.now, self.ttl = probes, now, ttl
        self.clock, self.pause, self.executor = clock, pause, executor
        self.lock = Lock()
        self.results, self.last, self.expires = {}, {}, {}
        self.running = set()

    def snapshot(self, force=False):
        with self.lock:
            start = [key for key in self.probes if key not in self.running
                     and (force or self.clock() >= self.expires.get(key, 0))]
            self.running.update(start)
            rows = []
            for group, (names, _) in self.probes.items():
                for key, name in names.items():
                    result = self.results.get(key, {**unknown("checking"), "checked_at": None, "latency_ms": None})
                    rows.append({"id": key, "name": name, **result, "pending": group in self.running})
        for key in start:
            self.executor.submit(self.check, key)
        return {"checked_at": self.now(), "services": rows}

    def check(self, group):
        names, probe = self.probes[group]
        negatives = {}
        retry = False
        try:
            for attempt in range(3):
                started = self.clock()
                try:
                    results = probe()
                except (subprocess.TimeoutExpired, httpx.TimeoutException, TimeoutError):
                    results = dict.fromkeys(names, unknown("timeout"))
                except (httpx.HTTPError, OSError, ValueError, RuntimeError, KeyError, TypeError, IndexError):
                    results = dict.fromkeys(names, unknown("offline"))
                latency = max(0, round((self.clock() - started) * 1000))
                checked_at = self.now()
                retry = False
                with self.lock:
                    for key in names:
                        result = dict(results[key])
                        if result["state"] == "failed":
                            previous_reason, count = negatives.get(key, (None, 0))
                            count = count + 1 if previous_reason == result["reason"] else 1
                            negatives[key] = result["reason"], count
                            if count < 2:
                                result = unknown(result["reason"] + "_unconfirmed")
                        else:
                            negatives.pop(key, None)
                        retry |= result["state"] == "unknown" and result["reason"] != "disabled"
                        result.update(checked_at=checked_at, latency_ms=latency)
                        if result["state"] in {"ok", "failed"}:
                            self.last[key] = {k: result[k] for k in ("state", "detail", "checked_at")}
                        if result["state"] == "unknown" and key in self.last:
                            result["last_known"] = self.last[key]
                        self.results[key] = result
                if not retry or attempt == 2:
                    break
                self.pause(0.25 * 2**attempt)
        finally:
            with self.lock:
                self.expires[group] = self.clock() + (min(self.ttl, 5) if retry else self.ttl)
                self.running.discard(group)
