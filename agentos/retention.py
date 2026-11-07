"""Ротация логов и осторожная уборка завершённых запусков."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil

from .state import Store

TERMINAL = frozenset({"done", "completed", "failed", "cancelled", "gave_up",
                      "verify_failed", "stuck"})


def cleanup_candidates(data_dir: str | Path, store: Store, days: int = 30,
                       now: datetime | None = None) -> list[Path]:
    """Найти только старые данные завершённых задач и старый wheelhouse."""
    root = Path(data_dir).expanduser().resolve()
    threshold = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    with store.connection() as db:
        tasks = [dict(row) for row in db.execute("SELECT id,status,created,project_id FROM tasks")]
        project_ids = {row["id"] for row in db.execute("SELECT id FROM projects")}
    candidates = []
    for task in tasks:
        if task["status"] not in TERMINAL or datetime.fromisoformat(task["created"]) >= threshold:
            continue
        for path in (root / "runs" / task["id"], root / "projects" / task["id"]):
            if (path.is_dir() and task["id"] not in project_ids
                    and not path.is_symlink() and root in path.resolve().parents):
                candidates.append(path)
    wheelhouse = root / "wheelhouse"
    if wheelhouse.is_dir():
        for path in wheelhouse.iterdir():
            if path.is_file() and not path.is_symlink() and root in path.resolve().parents and datetime.fromtimestamp(
                    path.stat().st_mtime, timezone.utc) < threshold:
                candidates.append(path)
    return candidates


def apply_cleanup(data_dir: str | Path, paths: list[Path]) -> int:
    """Удалить только уже отобранные пути внутри каталога данных."""
    root = Path(data_dir).expanduser().resolve()
    removed = 0
    for path in paths:
        absolute = path.absolute()
        if root not in absolute.parents or root not in absolute.resolve().parents or absolute.is_symlink():
            raise ValueError("Путь очистки вне каталога данных")
        if absolute.is_dir():
            shutil.rmtree(absolute)
        elif absolute.is_file():
            absolute.unlink()
        removed += 1
    return removed


def rotate_logs(log_dir: str | Path, max_bytes: int = 10_000_000,
                keep: int = 3) -> list[Path]:
    """Переименовать переполненные текстовые логи с ограничением истории."""
    directory = Path(log_dir).resolve()
    rotated = []
    if not directory.is_dir():
        return rotated
    for path in directory.glob("*.jsonl"):
        if path.is_symlink() or path.stat().st_size <= max_bytes:
            continue
        oldest = path.with_name(path.name + f".{keep}")
        oldest.unlink(missing_ok=True)
        for index in range(keep - 1, 0, -1):
            previous = path.with_name(path.name + f".{index}")
            if previous.exists() and not previous.is_symlink():
                previous.rename(path.with_name(path.name + f".{index + 1}"))
        path.rename(path.with_name(path.name + ".1"))
        rotated.append(path)
    return rotated
