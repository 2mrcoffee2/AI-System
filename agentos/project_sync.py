"""Подтверждаемая синхронизация копии проекта с папкой Windows."""

from __future__ import annotations

from datetime import datetime, timezone
import difflib
import hashlib
import json
import os
from pathlib import Path
import shutil
import uuid

EXCLUDED = frozenset({".git", "node_modules", ".venv", "__pycache__", ".agentos-trash"})
PUBLIC_ENV_TEMPLATES = frozenset({".env.example", ".env.sample", ".env.template"})


def _excluded(name: str) -> bool:
    lowered = name.casefold()
    return (name in EXCLUDED or lowered == ".env"
            or lowered.startswith(".env.") and lowered not in PUBLIC_ENV_TEMPLATES)


def _digest(path: Path) -> str:
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def _files(root: Path, limit: int) -> dict[str, str]:
    """Перечислить обычные файлы без перехода по ссылкам и без больших файлов."""
    result: dict[str, str] = {}
    if not root.exists():
        return result
    for directory, dirs, files in os.walk(root, followlinks=False):
        base = Path(directory)
        dirs[:] = [name for name in dirs if not _excluded(name)
                   and not (base / name).is_symlink()]
        for name in files:
            path = base / name
            if (_excluded(name) or path.is_symlink() or not path.is_file()
                    or path.stat().st_size > limit):
                continue
            result[path.relative_to(root).as_posix()] = _digest(path)
    return result


def _safe_path(root: Path, relative: str) -> Path:
    parts = Path(relative).parts
    if not parts or any(part in {".", ".."} or _excluded(part) for part in parts):
        raise ValueError("Недопустимый путь синхронизации")
    current = root
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("Ссылка в пути синхронизации запрещена")
    return current


def _copy(source: Path, target: Path, payload: bytes | None = None) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".agentos-tmp-" + uuid.uuid4().hex)
    try:
        if payload is None:
            shutil.copyfile(source, temporary)
        else:
            temporary.write_bytes(payload)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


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

    def _baseline(self) -> dict[str, str]:
        if not self.manifest.is_file():
            raise RuntimeError("Сначала выполните sync_in")
        return json.loads(self.manifest.read_text(encoding="utf-8"))["files"]

    def _source_baseline(self) -> dict[str, str]:
        data = json.loads(self.manifest.read_text(encoding="utf-8"))
        return data.get("source_files", data["files"])

    def _save(self, files: dict[str, str], source_files: dict[str, str]) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        target = self.manifest.with_suffix(".tmp")
        target.write_text(json.dumps({"files": files, "source_files": source_files},
                                     ensure_ascii=False, sort_keys=True), encoding="utf-8")
        os.replace(target, self.manifest)

    def sync_in(self) -> dict[str, int]:
        """Загрузить исходники, не затирая неподтверждённые изменения копии."""
        if not self.source.is_dir():
            raise FileNotFoundError("Папка Windows не существует")
        if self.manifest.exists() and self.plan()["changes"]:
            raise RuntimeError("В копии есть несинхронизированные изменения")
        incoming = _files(self.source, self.limit)
        previous = self._baseline() if self.manifest.exists() else {}
        self.work.mkdir(parents=True, exist_ok=True)
        for relative, digest in incoming.items():
            destination = _safe_path(self.work, relative)
            if not destination.is_file() or _digest(destination) != digest:
                _copy(_safe_path(self.source, relative), destination)
        for relative in previous.keys() - incoming.keys():
            _safe_path(self.work, relative).unlink(missing_ok=True)
        self._save(incoming, incoming)
        return {"copied": len(incoming)}

    def plan(self) -> dict:
        """Вернуть изменения копии и отпечаток плана для точного подтверждения."""
        baseline = self._baseline()
        for relative in baseline:
            file = _safe_path(self.work, relative)
            if file.is_file() and file.stat().st_size > self.limit:
                raise RuntimeError(f"Файл копии превышает лимит синхронизации: {relative}")
        current = _files(self.work, self.limit)
        changes = []
        for relative in sorted(baseline.keys() | current.keys()):
            before, after = baseline.get(relative), current.get(relative)
            if before == after:
                continue
            action = "delete" if after is None else ("add" if before is None else "modify")
            old_path = _safe_path(self.source, relative)
            new_path = _safe_path(self.work, relative)
            try:
                old = old_path.read_text(encoding="utf-8").splitlines(keepends=True) if old_path.is_file() and old_path.stat().st_size < 256_000 else []
                new = new_path.read_text(encoding="utf-8").splitlines(keepends=True) if new_path.is_file() and new_path.stat().st_size < 256_000 else []
                preview = "".join(difflib.unified_diff(old, new, fromfile="Windows/" + relative,
                                                      tofile="Копия/" + relative))[:24_000]
            except (UnicodeError, OSError):
                preview = "Двоичный файл или предпросмотр недоступен"
            changes.append({"path": relative, "action": action, "before": before,
                            "after": after, "diff": preview})
        payload = json.dumps(changes, ensure_ascii=False, sort_keys=True).encode("utf-8")
        return {"changes": changes, "digest": hashlib.sha256(payload).hexdigest()}

    def sync_out(self, expected_digest: str, confirm) -> dict:
        """Применить только показанный план после подтверждения человека."""
        plan = self.plan()
        if plan["digest"] != expected_digest:
            raise RuntimeError("План изменился; просмотрите изменения снова")
        if not confirm(plan):
            return {"applied": 0, "conflicts": [], "declined": True}
        baseline = self._baseline()
        source_baseline = self._source_baseline()
        conflicts: list[str] = []
        applied = 0
        for change in plan["changes"]:
            relative = change["path"]
            destination = _safe_path(self.source, relative)
            origin = _safe_path(self.work, relative)
            actual = _digest(destination) if destination.is_file() else None
            if actual != source_baseline.get(relative):
                if change["after"] is not None:
                    conflict = destination.with_name(destination.name + ".agentos-conflict")
                    _copy(origin, conflict)
                conflicts.append(relative)
                continue
            if change["action"] == "delete":
                trash = self.source / ".agentos-trash" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") / relative
                trash.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(destination, trash)
            else:
                if _digest(origin) != change["after"]:
                    raise RuntimeError("Файл копии изменился во время синхронизации")
                payload = origin.read_bytes()
                if destination.is_file():
                    original = destination.read_bytes()
                    if (original.count(b"\n") and original.count(b"\n") == original.count(b"\r\n")
                            and b"\x00" not in original):
                        try:
                            original.decode("utf-8")
                            payload.decode("utf-8")
                            payload = payload.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
                        except UnicodeError:
                            pass
                _copy(origin, destination, payload)
            applied += 1
            if change["after"] is None:
                baseline.pop(relative, None)
                source_baseline.pop(relative, None)
            else:
                baseline[relative] = change["after"]
                source_baseline[relative] = _digest(destination)
        self._save(baseline, source_baseline)
        return {"applied": applied, "conflicts": conflicts, "declined": False}
