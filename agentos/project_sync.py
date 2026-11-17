"""Подтверждаемая синхронизация копии проекта с папкой Windows."""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import threading
import uuid
from contextlib import contextmanager
from functools import wraps
from pathlib import Path

from .sync_fs import SyncFiles, directory

EXCLUDED = frozenset({".git", "node_modules", ".venv", "__pycache__", ".agentos-trash"})
PUBLIC_ENV_TEMPLATES = frozenset({".env.example", ".env.sample", ".env.template"})
_LOCK = threading.RLock()


def _excluded(name: str) -> bool:
    lowered = name.casefold()
    return (lowered in EXCLUDED or lowered == ".env"
            or lowered.startswith(".env.") and lowered not in PUBLIC_ENV_TEMPLATES)


def _digest(data):
    return hashlib.sha256(data).hexdigest() if data is not None else None


def _files(root: Path, limit: int) -> dict[str, str]:
    """Перечислить обычные файлы без перехода по ссылкам и без больших файлов."""
    return SyncFiles(root, limit, _excluded).files()


def _serialized(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        with self.locked():
            return method(self, *args, **kwargs)
    return call


class ProjectSync:
    """Manifest хранится вне рабочей копии, поэтому агент не может его менять."""

    def __init__(self, source: str | Path, work: str | Path, state_dir: str | Path,
                 max_file_mb: int = 50):
        self.source = Path(source).absolute()
        self.work = Path(work).absolute()
        self.state_dir = Path(state_dir).absolute()
        self.limit = max_file_mb * 1024 * 1024
        if self.source == self.work or self.source in self.work.parents or self.work in self.source.parents:
            raise ValueError("Исходная папка и копия должны быть раздельными")
        self.manifest = self.state_dir / "sync-manifest.json"
        self.input = SyncFiles(self.source, self.limit, _excluded)
        self.output = SyncFiles(self.work, self.limit, _excluded)

    @contextmanager
    def locked(self):
        import fcntl

        self.state_dir.mkdir(parents=True, exist_ok=True)
        with _LOCK, (self.state_dir / "sync.lock").open("a+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def _baseline(self) -> dict[str, str]:
        if not self.manifest.is_file():
            raise RuntimeError("Сначала выполните sync_in")
        files = json.loads(self.manifest.read_text(encoding="utf-8"))["files"]
        for relative in files:
            self.input.parts(relative)
        return files

    def _save(self, files: dict[str, str]) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        target = self.state_dir / ("sync-" + uuid.uuid4().hex + ".tmp")
        try:
            target.write_text(json.dumps({"files": files}, ensure_ascii=False, sort_keys=True), encoding="utf-8")
            os.replace(target, self.manifest)
        finally:
            target.unlink(missing_ok=True)

    @_serialized
    def sync_in(self) -> dict[str, int]:
        """Загрузить исходники, не затирая неподтверждённые изменения копии."""
        if not self.source.is_dir():
            raise FileNotFoundError("Папка Windows не существует")
        if self.manifest.exists() and self._plan()["changes"]:
            raise RuntimeError("В копии есть несинхронизированные изменения")
        incoming = _files(self.source, self.limit)
        previous = self._baseline() if self.manifest.exists() else {}
        self.work.mkdir(parents=True, exist_ok=True)
        for relative, digest in incoming.items():
            data = self.input.read(relative)
            if _digest(data) != digest:
                raise RuntimeError("Исходник изменился во время синхронизации")
            if _digest(self.output.read(relative)) != digest:
                self.output.write(relative, data)
        for relative in previous.keys() - incoming.keys():
            self.output.unlink(relative)
        self._save(incoming)
        return {"copied": len(incoming)}

    @_serialized
    def plan(self) -> dict:
        """Вернуть изменения копии и отпечаток плана для точного подтверждения."""
        return self._plan()

    def _plan(self):
        with directory(self.source):
            pass
        baseline = self._baseline()
        current = _files(self.work, self.limit)
        changes = []
        for relative in sorted(baseline.keys() | current.keys()):
            before, after = baseline.get(relative), current.get(relative)
            if before == after:
                continue
            action = "delete" if after is None else ("add" if before is None else "modify")
            old_data, new_data = self.input.read(relative), self.output.read(relative)
            if _digest(new_data) != after:
                raise RuntimeError("Копия изменилась при построении плана")
            try:
                old = old_data.decode("utf-8").splitlines(keepends=True) if old_data is not None and len(old_data) < 256_000 else []
                new = new_data.decode("utf-8").splitlines(keepends=True) if new_data is not None and len(new_data) < 256_000 else []
                preview = "".join(difflib.unified_diff(old, new, fromfile="Windows/" + relative,
                                                      tofile="Копия/" + relative))[:24_000]
            except (UnicodeError, OSError):
                preview = "Двоичный файл или предпросмотр недоступен"
            changes.append({"path": relative, "action": action, "before": before,
                            "after": after, "diff": preview})
        payload = json.dumps(changes, ensure_ascii=False, sort_keys=True).encode("utf-8")
        return {"changes": changes, "digest": hashlib.sha256(payload).hexdigest()}

    @_serialized
    def sync_out(self, expected_digest: str, confirm) -> dict:
        """Применить только показанный план после подтверждения человека."""
        plan = self._plan()
        if plan["digest"] != expected_digest:
            raise RuntimeError("План изменился; просмотрите изменения снова")
        if not confirm(plan):
            return {"applied": 0, "conflicts": [], "declined": True}
        baseline = self._baseline()
        conflicts: list[str] = []
        applied = 0
        for change in plan["changes"]:
            relative = change["path"]
            data = self.output.read(relative)
            if _digest(data) != change["after"]:
                raise RuntimeError("Файл копии изменился во время синхронизации")
            actual = _digest(self.input.read(relative))
            if actual != baseline.get(relative):
                if data is not None:
                    self.input.write(relative + ".agentos-conflict-" + uuid.uuid4().hex, data)
                conflicts.append(relative)
                continue
            if change["action"] == "delete":
                self.input.trash(relative)
            else:
                self.input.write(relative, data)
            applied += 1
            if change["after"] is None:
                baseline.pop(relative, None)
            else:
                baseline[relative] = change["after"]
            self._save(baseline)
        self._save(baseline)
        return {"applied": applied, "conflicts": conflicts, "declined": False}
