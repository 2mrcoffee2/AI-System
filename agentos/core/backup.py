"""T15.1: `agentos backup` и `restore` — база, рецепты, сгенерированные инструменты, конфиг без секретов.

Секреты живут только в `.env` (правило AGENTS.md) и в архив никогда не попадают:
и при создании архива, и при восстановлении путь `.env` отбрасывается явно (fail-closed),
а не только тем, что он не входит в список источников.
"""

from __future__ import annotations

import tarfile
from collections.abc import Iterator
from pathlib import Path

FORBIDDEN_NAMES = {".env"}


def _is_forbidden(name: str) -> bool:
    parts = Path(name).parts
    return any(part in FORBIDDEN_NAMES or part.startswith(".env.") for part in parts)


def _data_sources(data_dir: Path) -> Iterator[tuple[str, Path]]:
    for filename in ("state.sqlite", "communications.sqlite"):
        path = data_dir / filename
        if path.is_file():
            yield f"data/{filename}", path


def _tree_sources(root: Path, prefix: str) -> Iterator[tuple[str, Path]]:
    if not root.is_dir():
        return
    for path in sorted(root.rglob("*")):
        if path.is_file() and not _is_forbidden(path.name):
            yield f"{prefix}/{path.relative_to(root)}", path


def _config_sources(cfg_root: Path) -> Iterator[tuple[str, Path]]:
    for filename in ("config.yaml", "config.local.yaml"):
        path = cfg_root / filename
        if path.is_file() and not _is_forbidden(filename):
            yield filename, path


def backup_sources(cfg_root: Path, data_dir: Path) -> list[tuple[str, Path]]:
    """Список (имя в архиве, путь на диске) без секретов: БД, рецепты, инструменты, конфиг."""
    sources = list(_data_sources(data_dir))
    sources += list(_tree_sources(cfg_root / "skills", "skills"))
    sources += list(_tree_sources(cfg_root / "tools" / "generated", "tools/generated"))
    sources += list(_config_sources(cfg_root))
    return [(name, path) for name, path in sources if not _is_forbidden(name)]


def create_backup(cfg_root: Path, data_dir: Path, out_path: Path) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(out_path, "w:gz") as archive:
        for name, path in backup_sources(Path(cfg_root), Path(data_dir)):
            archive.add(path, arcname=name)
    return out_path


class RestoreError(ValueError):
    """Архив непригоден для восстановления."""


def restore_backup(archive_path: Path, cfg_root: Path, data_dir: Path) -> list[str]:
    """Распаковать архив, отбросив любой путь-обход (`..`) или `.env`. Возвращает список восстановленных имён."""
    cfg_root, data_dir = Path(cfg_root), Path(data_dir)
    restored = []
    with tarfile.open(archive_path, "r:gz") as archive:
        for member in archive.getmembers():
            if not member.isfile():
                continue
            name = member.name
            if ".." in Path(name).parts or Path(name).is_absolute():
                raise RestoreError(f"Архив содержит недопустимый путь: {name}")
            if _is_forbidden(name):
                raise RestoreError(f"Архив содержит секретный файл, восстановление отменено: {name}")
            if name.startswith("data/"):
                dest = data_dir / name.removeprefix("data/")
            else:
                dest = cfg_root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(member) as source, open(dest, "wb") as target:
                target.write(source.read())
            restored.append(name)
    return restored
