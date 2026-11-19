"""Единая блокировка видеопамяти между Ollama и ComfyUI (T17.3).

На GTX 1660 Ti 6 ГБ модель Ollama и Pony XL не помещаются вместе, а кадр
идёт около 180 с. Поэтому:

* кодовые задачи, диалоги и 3D держат *разделяемую* блокировку на всё время
  выполнения (несколько процессов: панель и CLI);
* генерация изображения берёт *исключительную* блокировку: ждёт окончания
  задач с моделью на GPU, выгружает модели Ollama (`keep_alive: 0`),
  генерирует и после кадра просит ComfyUI освободить память (`/free`).

Блокировка — файл `gpu.lock` в каталоге данных (flock), поэтому работает
между процессами. Ожидание видно в журнале задачи как этап `gpu_wait`.
"""

from __future__ import annotations

import fcntl
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx

WAIT_REASON_IMAGE = "Генерация ждёт: идёт задача с моделью Ollama на GPU"
WAIT_REASON_MODEL = "Задача ждёт: ComfyUI генерирует кадр на GPU"


class GpuBusy(InterruptedError):
    """Ожидание GPU прервано отменой или остановкой."""


class GpuCoordinator:
    def __init__(self, data_dir: str | Path, ollama_url: str | None = None, *, transport=None,
                 poll_s: float = 1.0, clock=time.monotonic):
        self.path = Path(data_dir) / "gpu.lock"
        self.ollama_url = (ollama_url or "").rstrip("/")
        self.transport = transport
        self.poll_s = poll_s
        self.clock = clock

    def _open(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        return os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)

    @contextmanager
    def _hold(self, mode: int, reason: str, on_wait=None, cancel: threading.Event | None = None):
        fd = self._open()
        try:
            notified = False
            while True:
                try:
                    fcntl.flock(fd, mode | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if cancel is not None and cancel.is_set():
                        raise GpuBusy(reason) from None
                    if not notified and on_wait is not None:
                        on_wait(reason)
                        notified = True
                    if cancel is not None:
                        cancel.wait(self.poll_s)
                    else:
                        time.sleep(self.poll_s)
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    def model_work(self, on_wait=None, cancel=None):
        """Разделяемая блокировка: задачи с моделью Ollama могут идти вместе, но не с генерацией."""
        return self._hold(fcntl.LOCK_SH, WAIT_REASON_MODEL, on_wait, cancel)

    def image_work(self, on_wait=None, cancel=None):
        """Исключительная блокировка на время одного кадра."""
        return self._hold(fcntl.LOCK_EX, WAIT_REASON_IMAGE, on_wait, cancel)

    @contextmanager
    def idle_image_lock(self):
        """Занять GPU только если его прямо сейчас не использует другая задача."""
        fd = self._open()
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
            else:
                yield True
        finally:
            os.close(fd)

    def _local_ollama(self) -> bool:
        endpoint = urlsplit(self.ollama_url)
        return bool(self.ollama_url) and endpoint.hostname in {"localhost", "127.0.0.1", "::1"}

    def unload_ollama(self, *, timeout: float = 30) -> list[str]:
        """Выгрузить все загруженные модели Ollama (`keep_alive: 0`); вернуть их имена."""
        if not self._local_ollama():
            return []
        unloaded = []
        with httpx.Client(base_url=self.ollama_url, trust_env=False, timeout=timeout, transport=self.transport) as client:
            response = client.get("/api/ps")
            response.raise_for_status()
            for item in response.json().get("models", []):
                name = item.get("name") or item.get("model")
                if not isinstance(name, str):
                    continue
                result = client.post("/api/generate", json={"model": name, "keep_alive": 0})
                if result.status_code >= 400:
                    # Модель эмбеддингов не принимает generate: выгружаем через embed.
                    result = client.post("/api/embed", json={"model": name, "input": "", "keep_alive": 0})
                if result.status_code < 400:
                    unloaded.append(name)
        return unloaded


def coordinator_for(router, data_dir) -> GpuCoordinator:
    return GpuCoordinator(data_dir, router.cfg.ollama.base_url)
