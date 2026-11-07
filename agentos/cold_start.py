"""Проверка инструкции запуска из README в отдельной песочнице."""

from __future__ import annotations

from pathlib import Path
import re
import shutil
import tempfile

from .tools import DockerExecutor, Workspace


def readme_commands(text: str) -> str:
    """Взять shell-блок из раздела запуска без выполнения на хосте."""
    section = re.search(r"(?im)^##\s+(?:как запустить|запуск|quick start|getting started)\s*$", text)
    if section is None:
        raise ValueError("README не содержит раздела запуска")
    tail = text[section.end():]
    next_section = re.search(r"(?m)^##\s+", tail)
    if next_section:
        tail = tail[:next_section.start()]
    blocks = re.findall(r"(?s)```(?:bash|sh|shell)\s*\n(.*?)\n```", tail)
    commands = "\n".join(blocks).strip()
    if not commands:
        raise ValueError("В README нет команд запуска в блоке bash")
    return commands


def cold_start(workspace: str | Path, image: str, memory: str = "2g",
               cpus: float = 2.0) -> bool:
    """Скопировать проект и выполнить README в новом Docker-контейнере без сети."""
    root = Path(workspace).resolve()
    commands = readme_commands((root / "README.md").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="agentos-cold-start-") as temporary:
        clean = Path(temporary) / "work"
        shutil.copytree(root, clean, ignore=shutil.ignore_patterns(
            ".git", ".venv", "node_modules", "__pycache__", ".env", ".env.*"))
        executor = DockerExecutor(Workspace(clean), image, memory, cpus, False)
        result = executor.run("set -e\n" + commands, 300)
        return result.exit_code == 0 and not result.timed_out
