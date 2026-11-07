"""Диагностика окружения с конкретными подсказками по исправлению."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import sys

from .resources import available_memory_mb


@dataclass(frozen=True)
class Finding:
    name: str
    ok: bool
    detail: str
    action: str


def diagnose(cfg, *, command_runner=subprocess.run, memory_reader=available_memory_mb,
             disk_reader=shutil.disk_usage) -> list[Finding]:
    """Проверить доступные службы и права без изменения системы."""
    findings = []
    findings.append(Finding("Python", sys.version_info >= (3, 12),
                            sys.version.split()[0], "Установите Python 3.12 в WSL Ubuntu"))
    try:
        in_wsl = "microsoft" in Path("/proc/version").read_text(encoding="utf-8").casefold()
    except OSError:
        in_wsl = False
    findings.append(Finding("WSL", in_wsl, "Ubuntu в WSL" if in_wsl else "Не WSL",
                            "Откройте Ubuntu через wsl.exe"))
    free_memory = memory_reader()
    findings.append(Finding("ОЗУ", free_memory >= cfg.resources.min_free_memory_mb,
                            f"свободно {free_memory} МБ",
                            "Освободите память или измените memory в .wslconfig"))
    free_disk = disk_reader(cfg.root).free // (1024 * 1024)
    findings.append(Finding("Диск", free_disk >= cfg.resources.min_free_disk_mb,
                            f"свободно {free_disk} МБ", "Освободите место: df -h"))
    findings.append(Finding("Конфиг", cfg.root.is_dir(), str(cfg.root),
                            "Укажите --config /путь/config.yaml"))
    data_dir = Path(os.environ.get("AGENTOS_DATA", "~/.local/share/agentos")).expanduser()
    writable = data_dir if data_dir.exists() else data_dir.parent
    findings.append(Finding("Права", os.access(writable, os.W_OK), str(data_dir),
                            "Исправьте права на каталог данных Agent-OS"))
    for name, args, hint in (
        ("Docker", ["docker", "version", "--format", "{{.Server.Version}}"],
         "Запустите Docker Desktop с интеграцией WSL"),
        ("Образ Python", ["docker", "image", "inspect", cfg.sandbox.image],
         "Выполните agentos sandbox build"),
    ):
        try:
            result = command_runner(args, capture_output=True, text=True, timeout=10,
                                    check=False)
            findings.append(Finding(name, result.returncode == 0,
                                    (result.stdout or result.stderr).strip()[:100], hint))
        except (OSError, subprocess.TimeoutExpired):
            findings.append(Finding(name, False, "недоступно", hint))
    try:
        result = command_runner(["powershell.exe", "-NoProfile", "-Command",
                                 "Test-Path (Join-Path $env:USERPROFILE '.wslconfig')"],
                                capture_output=True, text=True, timeout=10, check=False)
        exists = result.returncode == 0 and result.stdout.strip().casefold() == "true"
        findings.append(Finding(".wslconfig", exists, result.stdout.strip(),
                                "Создайте %USERPROFILE%\\.wslconfig с лимитами memory и processors"))
    except (OSError, subprocess.TimeoutExpired):
        findings.append(Finding(".wslconfig", False, "недоступно",
                                "Проверьте файл %USERPROFILE%\\.wslconfig в Windows"))
    return findings


def diagnose_models(router) -> list[Finding]:
    """Проверить Ollama и установленные модели по ролям."""
    try:
        version = router.ping()
        findings = [Finding("Ollama", True, str(version), "")]
        for role, model, installed in router.check_roles():
            findings.append(Finding(f"Модель {role}", installed, model,
                                    f"ollama pull {model}"))
        return findings
    except Exception as error:
        return [Finding("Ollama", False, type(error).__name__,
                        "Запустите Ollama в Windows и проверьте http://localhost:11434")]
