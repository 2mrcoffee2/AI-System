"""Единственное место, знающее расположение корня репозитория и скриптов-данных.

Скрипты-данные (agentos/scripts_data/) — это `.py`-файлы, которые никогда не
импортируются как модули пакета: они читаются как текст и отправляются в
Docker-песочницу (там их исполняет Blender или отдельный интерпретатор),
либо копируются рядом с результатами задачи. `REPO_ROOT` указывает на корень
репозитория при разработке (editable-установка) или на префикс установки,
если пакет установлен обычным образом вне репозитория.
"""

from __future__ import annotations

import sys
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = PACKAGE_DIR / "scripts_data"


def _find_repo_root() -> Path:
    candidate = PACKAGE_DIR.parent
    if (candidate / "config.yaml").is_file():
        return candidate
    return Path(sys.prefix)


REPO_ROOT = _find_repo_root()


def read_script(name: str) -> str:
    """Прочитать содержимое скрипта-данных по имени файла в scripts_data/."""
    return (SCRIPTS_DIR / name).read_text(encoding="utf-8")


def repo_file(*parts: str) -> Path:
    """Путь к файлу относительно корня репозитория (docs/, licenses/, assets/...)."""
    return REPO_ROOT.joinpath(*parts)
