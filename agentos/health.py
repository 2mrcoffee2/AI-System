"""Короткая проверка здоровья локальных компонентов."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sqlite3
import subprocess

import httpx


@dataclass(frozen=True)
class Health:
    component: str
    ok: bool
    detail: str


def check_health(router, data_dir: str | Path, panel_port: int = 8765,
                 *, http_client=httpx, command_runner=subprocess.run) -> list[Health]:
    """Вернуть состояния панели, Ollama, Docker и SQLite."""
    output = []
    try:
        response = http_client.get(f"http://127.0.0.1:{panel_port}/", timeout=3)
        output.append(Health("panel", response.status_code == 200, str(response.status_code)))
    except Exception as error:
        output.append(Health("panel", False, type(error).__name__))
    try:
        output.append(Health("ollama", bool(router.ping()), "отвечает"))
    except Exception as error:
        output.append(Health("ollama", False, type(error).__name__))
    try:
        process = command_runner(["docker", "info", "--format", "{{.ServerVersion}}"],
                                 capture_output=True, text=True, timeout=5, check=False)
        output.append(Health("docker", process.returncode == 0,
                             process.stdout.strip() if process.returncode == 0 else "недоступен"))
    except (OSError, subprocess.TimeoutExpired):
        output.append(Health("docker", False, "недоступен"))
    database = Path(data_dir).expanduser() / "state.sqlite"
    try:
        with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as db:
            valid = db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        output.append(Health("state", valid, "SQLite"))
    except (OSError, sqlite3.Error):
        output.append(Health("state", False, "база недоступна"))
    return output
