"""Резервная копия конфигурации и состояния без секретных .env файлов."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
import sqlite3
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED


def _files(repo: Path, data: Path) -> list[tuple[Path, str]]:
    paths = []
    config = repo / "config.yaml"
    if config.is_file():
        paths.append((config, "config.yaml"))
    for base, prefix in ((repo / "skills", "skills"),
                         (repo / "tools" / "generated", "tools/generated"),
                         (data / "projects", "data/projects")):
        if not base.is_dir():
            continue
        for file in base.rglob("*"):
            if not file.is_file() or file.is_symlink():
                continue
            relative = file.relative_to(base)
            if any(part in {"work", ".git", "__pycache__", ".venv"}
                   or part == ".env" or part.startswith(".env.") for part in relative.parts):
                continue
            if base == data / "projects" and file.name not in {
                    "memory.sqlite", "recipes.sqlite", "sync-manifest.json"}:
                continue
            paths.append((file, prefix + "/" + relative.as_posix()))
    return paths


def create_backup(repo_root: str | Path, data_dir: str | Path, output: str | Path) -> Path:
    """Сделать согласованный снимок SQLite и архив с контрольными суммами."""
    repo, data, archive_path = (Path(item).expanduser().resolve()
                                for item in (repo_root, data_dir, output))
    if archive_path == repo or repo in archive_path.parents or archive_path == data or data in archive_path.parents:
        raise ValueError("Архив должен лежать вне репозитория и каталога данных")
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, str] = {}
    with tempfile.TemporaryDirectory(prefix="agentos-backup-") as temporary:
        staged = Path(temporary)
        files = []
        for source, name in _files(repo, data):
            if source.suffix == ".sqlite":
                target = staged / (hashlib.sha256(name.encode("utf-8")).hexdigest() + ".sqlite")
                with sqlite3.connect(source) as original, sqlite3.connect(target) as copy:
                    original.backup(copy)
                files.append((target, name))
            else:
                files.append((source, name))
        for name in ("state.sqlite", "communications.sqlite"):
            source = data / name
            if not source.is_file():
                continue
            target = staged / name
            with sqlite3.connect(source) as original, sqlite3.connect(target) as copy:
                original.backup(copy)
            files.append((target, "data/" + name))
        with ZipFile(archive_path, "w", ZIP_DEFLATED) as archive:
            for source, name in files:
                payload = source.read_bytes()
                manifest[name] = hashlib.sha256(payload).hexdigest()
                archive.writestr(name, payload)
            archive.writestr("MANIFEST.json", json.dumps(manifest, sort_keys=True))
    return archive_path


def restore_backup(archive_path: str | Path, target_dir: str | Path) -> Path:
    """Проверить имена и хеши до записи в пустой каталог."""
    target = Path(target_dir).expanduser().resolve()
    if target.exists() and any(target.iterdir()):
        raise ValueError("Восстанавливать можно только в пустую папку")
    with ZipFile(archive_path) as archive:
        manifest = json.loads(archive.read("MANIFEST.json"))
        if not isinstance(manifest, dict):
            raise ValueError("Манифест архива повреждён")
        expected = set(manifest) | {"MANIFEST.json"}
        if set(archive.namelist()) != expected:
            raise ValueError("Состав архива не совпадает с манифестом")
        if len(archive.infolist()) != len(expected):
            raise ValueError("Повторяющиеся записи в архиве запрещены")
        if sum(info.file_size for info in archive.infolist()) > 2 * 1024 * 1024 * 1024:
            raise ValueError("Архив превышает общий лимит распаковки")
        payloads: dict[str, bytes] = {}
        for info in archive.infolist():
            name = info.filename
            parts = PurePosixPath(name).parts
            if (name != "MANIFEST.json" and
                    (not parts or name.startswith("/") or ".." in parts
                     or "\\" in name or ":" in name or any(part == ".env" or part.startswith(".env.")
                                              for part in parts))):
                raise ValueError("Небезопасный путь в архиве")
            if info.external_attr >> 16 & 0o170000 == 0o120000:
                raise ValueError("Ссылки в архиве запрещены")
            if info.file_size > 512 * 1024 * 1024:
                raise ValueError("Файл в архиве превышает лимит")
            if name == "MANIFEST.json":
                continue
            payload = archive.read(name)
            if hashlib.sha256(payload).hexdigest() != manifest[name]:
                raise ValueError("Контрольная сумма архива не совпадает")
            payloads[name] = payload
    target.mkdir(parents=True, exist_ok=True)
    for name, payload in payloads.items():
        destination = target / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(payload)
    return target
