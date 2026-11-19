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

from .paths import ProjectPathMissing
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


UNITY_TOP = frozenset({"assets", "projectsettings"})
UNITY_EXCLUDED = frozenset({"library", "temp", "logs", "obj", "builds", "usersettings", ".vs"})


def unity_allowed(relative: str, is_dir: bool = False) -> bool:
    """Unity-проект: только Assets/, ProjectSettings/ и Packages/manifest.json; служебные папки никогда."""
    lowered = [part.casefold() for part in relative.split("/") if part]
    if not lowered or any(part in UNITY_EXCLUDED for part in lowered):
        return False
    if lowered[0] in UNITY_TOP:
        return True
    if is_dir:
        return lowered == ["packages"]
    return lowered == ["packages", "manifest.json"]


def sync_profile(source: Path) -> str:
    """unity — если проект отмечен как Unity или похож на него; иначе обычный."""
    settings = source / ".agentos" / "project.yaml"
    try:
        if (settings.is_file() and not settings.is_symlink()
                and "stack: unity" in settings.read_text(encoding="utf-8", errors="replace")):
            return "unity"
    except OSError:
        pass
    version = source / "ProjectSettings" / "ProjectVersion.txt"
    if (source / "Assets").is_dir() and version.is_file() and not version.is_symlink():
        return "unity"
    return "default"


def _meta_owner(relative: str) -> str | None:
    """Путь ассета для файла .meta (Assets/Player.cs.meta → Assets/Player.cs)."""
    return relative[:-5] if relative.endswith(".meta") else None


def _serialized(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        with self.locked():
            return method(self, *args, **kwargs)
    return call


class ProjectSync:
    """Manifest хранится вне рабочей копии, поэтому агент не может его менять."""

    def __init__(self, source: str | Path, work: str | Path, state_dir: str | Path,
                 max_file_mb: int = 50, profile: str | None = None):
        self.source = Path(source).absolute()
        self.work = Path(work).absolute()
        self.state_dir = Path(state_dir).absolute()
        self.limit = max_file_mb * 1024 * 1024
        if self.source == self.work or self.source in self.work.parents or self.work in self.source.parents:
            raise ValueError("Исходная папка и копия должны быть раздельными")
        self.manifest = self.state_dir / "sync-manifest.json"
        self.profile = profile or sync_profile(self.source)
        allowed = unity_allowed if self.profile == "unity" else None
        self.input = SyncFiles(self.source, self.limit, _excluded, allowed)
        self.output = SyncFiles(self.work, self.limit, _excluded, allowed)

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
        blocked = []
        if self.manifest.exists():
            changes = self._plan()["changes"]
            if any(not change.get("blocked") for change in changes):
                raise RuntimeError("В копии есть несинхронизированные изменения")
            # .meta, созданные или изменённые агентом, не переносятся: копия возвращается к Windows.
            blocked = [change["path"] for change in changes if change.get("blocked")]
        incoming = self.input.files()
        previous = self._baseline() if self.manifest.exists() else {}
        for relative in blocked:
            if relative not in incoming:
                self.output.unlink(relative)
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
        try:
            with directory(self.source):
                pass
        except (FileNotFoundError, NotADirectoryError) as error:
            raise ProjectPathMissing() from error
        baseline = self._baseline()
        try:
            current = self.output.files()
        except (FileNotFoundError, NotADirectoryError) as error:
            raise ProjectPathMissing() from error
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
        if self.profile == "unity":
            changes = self._unity_meta(changes, baseline)
        payload = json.dumps(changes, ensure_ascii=False, sort_keys=True).encode("utf-8")
        return {"changes": changes, "digest": hashlib.sha256(payload).hexdigest()}

    @staticmethod
    def _unity_meta(changes: list[dict], baseline: dict[str, str]) -> list[dict]:
        """.meta не создаются и не меняются агентом; удаление ассета уносит его .meta в корзину."""
        deleted = {change["path"] for change in changes if change["action"] == "delete"}
        listed = {change["path"] for change in changes}
        for change in changes:
            owner = _meta_owner(change["path"])
            if owner is None:
                continue
            if change["action"] == "delete" and owner in deleted:
                change["companion"] = owner
            else:
                change["blocked"] = "Файлы .meta создаёт и меняет Unity; Agent-OS их не переносит"
        for path in sorted(deleted):
            meta = path + ".meta"
            if _meta_owner(path) is None and meta in baseline and meta not in listed:
                changes.append({"path": meta, "action": "delete", "before": baseline[meta], "after": None,
                                "companion": path, "diff": f"Удаляется вместе с {path}"})
        return sorted(changes, key=lambda change: change["path"])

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
        blocked: list[str] = []
        batches: dict[str, str] = {}
        applied = 0
        for change in plan["changes"]:
            relative = change["path"]
            if change.get("blocked"):
                blocked.append(relative)
                continue
            data = self.output.read(relative)
            # .meta-спутник удалённого ассета может оставаться в копии без изменений.
            expected = change["before"] if change.get("companion") and data is not None else change["after"]
            if _digest(data) != expected:
                raise RuntimeError("Файл копии изменился во время синхронизации")
            actual = _digest(self.input.read(relative))
            if actual != baseline.get(relative):
                if data is not None and not change.get("companion"):
                    self.input.write(relative + ".agentos-conflict-" + uuid.uuid4().hex, data)
                conflicts.append(relative)
                continue
            if change["action"] == "delete":
                pair = change.get("companion") or relative
                self.input.trash(relative, batches.setdefault(pair, uuid.uuid4().hex))
                if change.get("companion") and data is not None:
                    self.output.unlink(relative)
            else:
                self.input.write(relative, data)
            applied += 1
            if change["after"] is None:
                baseline.pop(relative, None)
            else:
                baseline[relative] = change["after"]
            self._save(baseline)
        self._save(baseline)
        result = {"applied": applied, "conflicts": conflicts, "declined": False}
        if blocked:
            result["blocked"] = blocked
        return result
