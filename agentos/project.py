"""Проекты и режим конфиденциальности.

Режим хранится в файле `.agentos-project.yaml` в папке проекта:

    mode: confidential   # облако закрыто полностью (по умолчанию)
    mode: open           # облако разрешено, но только с подтверждением каждого запроса
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from .config import Config

PROJECT_FILE = ".agentos-project.yaml"


@dataclass(frozen=True)
class Project:
    name: str
    path: Path
    mode: str  # confidential | open

    @property
    def is_open(self) -> bool:
        return self.mode == "open"


def load_project(path: str | Path, cfg: Config) -> Project:
    p = Path(path).resolve()
    mode = cfg.projects.default_mode
    f = p / PROJECT_FILE
    if f.is_file():
        data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        mode = data.get("mode", mode)
    if mode not in ("confidential", "open"):
        # Неизвестное значение трактуем как самый строгий режим.
        mode = "confidential"
    return Project(name=p.name, path=p, mode=mode)
