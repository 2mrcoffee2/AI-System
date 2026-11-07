"""Проверка свободных ресурсов перед запуском модели."""

from __future__ import annotations

from pathlib import Path
import shutil


def available_memory_mb(meminfo: str | Path = "/proc/meminfo") -> int:
    """Вернуть MemAvailable Linux, при отсутствии файла — ноль."""
    try:
        for line in Path(meminfo).read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def resource_problem(path: str | Path, min_memory_mb: int,
                     min_disk_mb: int, memory_mb: int | None = None,
                     disk_mb: int | None = None) -> str | None:
    """Вернуть понятную причину для паузы или None."""
    free_memory = available_memory_mb() if memory_mb is None else memory_mb
    free_disk = shutil.disk_usage(path).free // (1024 * 1024) if disk_mb is None else disk_mb
    if free_memory < min_memory_mb:
        return f"Мало свободной ОЗУ: {free_memory} МБ, нужно {min_memory_mb} МБ"
    if free_disk < min_disk_mb:
        return f"Мало места на диске: {free_disk} МБ, нужно {min_disk_mb} МБ"
    return None
