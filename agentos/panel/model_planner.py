"""Прогрев следующей модели Ollama только при достаточной видеопамяти (T19.2)."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from urllib.parse import urlsplit

import httpx


def free_vram_mib(run=subprocess.run) -> float | None:
    try:
        result = run(["nvidia-smi", "--query-gpu=memory.total,memory.used", "--format=csv,noheader,nounits"],
                     capture_output=True, text=True, timeout=10, check=False)
        total, used = (float(value) for value in result.stdout.strip().splitlines()[0].split(","))
        return total - used if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return None


class ModelPlanner:
    def __init__(self, cfg, *, transport=None, free_vram: Callable[[], float | None] = free_vram_mib):
        self.cfg = cfg
        self.transport = transport
        self.free_vram = free_vram

    def _client(self):
        return httpx.Client(base_url=self.cfg.ollama.base_url.rstrip("/"), trust_env=False, timeout=600,
                            transport=self.transport)

    def _local(self) -> bool:
        return urlsplit(self.cfg.ollama.base_url).hostname in {"localhost", "127.0.0.1", "::1"}

    def model_size_mib(self, client, model: str) -> float | None:
        for item in client.get("/api/tags").json().get("models", []):
            if item.get("name") in {model, model + ":latest"} and isinstance(item.get("size"), int):
                return item["size"] / 2**20
        return None

    def decide(self, role: str) -> tuple[bool, str]:
        """Можно ли прогреть роль: модель помещается в свободную видеопамять с запасом."""
        if not self.cfg.scheduling.prewarm or role not in self.cfg.roles or not self._local():
            return False, "прогрев выключен или роль неизвестна"
        free = self.free_vram()
        if free is None:
            return False, "свободная видеопамять неизвестна (nvidia-smi недоступна)"
        try:
            with self._client() as client:
                size = self.model_size_mib(client, self.cfg.roles[role].model)
        except (httpx.HTTPError, ValueError):
            return False, "Ollama недоступна"
        if size is None:
            return False, "размер модели неизвестен"
        needed = size + self.cfg.scheduling.prewarm_margin_mib
        if free < needed or free <= size:
            return False, f"мало видеопамяти: свободно {free:.0f} МиБ, нужно {needed:.0f} МиБ"
        return True, f"свободно {free:.0f} МиБ, модель {size:.0f} МиБ"

    def prewarm(self, role: str) -> tuple[bool, str]:
        allowed, reason = self.decide(role)
        if not allowed:
            return False, reason
        spec = self.cfg.roles[role]
        try:
            with self._client() as client:
                # Пустой запрос только загружает модель (документированный способ Ollama).
                client.post("/api/generate", json={"model": spec.model,
                                                   "keep_alive": spec.keep_alive or self.cfg.ollama.keep_alive}
                            ).raise_for_status()
        except httpx.HTTPError as error:
            return False, "прогрев не удался: " + type(error).__name__
        return True, reason
