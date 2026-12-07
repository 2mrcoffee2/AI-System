"""T14.3: `agentos doctor` — проверка окружения без вывода секретов.

Каждая проверка независима и принимает подставные зависимости (транспорт httpx,
запуск процесса, чтение диска) для теста без настоящей Ollama/Docker/ComfyUI.
Значения секретов (токены) никогда не печатаются — только факт "задан"/"не задан".
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

MIN_FREE_DISK_GB = 5


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str = ""


def check_ollama(base_url: str, *, transport=None) -> Check:
    try:
        with httpx.Client(base_url=base_url.rstrip("/"), trust_env=False, timeout=5,
                          transport=transport) as client:
            response = client.get("/api/tags")
        if response.status_code == 200:
            return Check("Ollama", True, base_url)
        return Check("Ollama", False, f"{base_url} ответил {response.status_code}")
    except httpx.HTTPError:
        return Check("Ollama", False, f"{base_url} недоступна")


def check_docker(run: Callable = subprocess.run) -> Check:
    try:
        result = run(["docker", "version", "--format", "{{.Server.Version}}"],
                     capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return Check("Docker", False, "команда docker не найдена или не отвечает")
    if result.returncode != 0:
        return Check("Docker", False, "Docker daemon не отвечает: запустите Docker Desktop")
    return Check("Docker", True, result.stdout.strip())


def check_sandbox_image(image: str, *, image_present: Callable[[str], bool]) -> Check:
    if image_present(image):
        return Check(f"Образ {image}", True, "собран")
    return Check(f"Образ {image}", False, "не собран: agentos sandbox build --all")


def check_comfyui(endpoint: str, *, transport=None) -> Check:
    try:
        with httpx.Client(base_url=endpoint.rstrip("/"), trust_env=False, timeout=5,
                          transport=transport) as client:
            response = client.get("/system_stats")
        if response.status_code == 200:
            return Check("ComfyUI", True, endpoint)
        return Check("ComfyUI", False, f"{endpoint} ответил {response.status_code}")
    except httpx.HTTPError:
        return Check("ComfyUI", False, f"{endpoint} недоступен")


def check_disk(root: Path, *, disk_usage: Callable = shutil.disk_usage,
               min_free_gb: float = MIN_FREE_DISK_GB) -> Check:
    try:
        usage = disk_usage(root)
    except OSError:
        return Check("Диск", False, f"не удалось проверить {root}")
    free_gb = usage.free / 2**30
    if free_gb < min_free_gb:
        return Check("Диск", False, f"свободно {free_gb:.1f} ГБ, меньше {min_free_gb:g} ГБ")
    return Check("Диск", True, f"свободно {free_gb:.1f} ГБ")


def check_project_paths(roots: list[str], *, is_dir: Callable[[Path], bool] | None = None) -> list[Check]:
    is_dir = is_dir or Path.is_dir
    checks = []
    for raw in roots:
        path = Path(raw)
        ok = is_dir(path)
        checks.append(Check(f"Папка проектов {raw}", ok, "" if ok else "путь не найден"))
    return checks


def check_telegram_token(*, enabled: bool, env: dict | None = None) -> Check:
    env = os.environ if env is None else env
    if not enabled:
        return Check("Telegram", True, "отключён (telegram.enabled: false)")
    if env.get("TELEGRAM_BOT_TOKEN"):
        return Check("Telegram", True, "TELEGRAM_BOT_TOKEN задан")
    return Check("Telegram", False, "TELEGRAM_BOT_TOKEN не задан в .env")


def run_checks(cfg, *, transport=None, docker_run: Callable = subprocess.run,
               image_present: Callable[[str], bool] | None = None,
               disk_usage: Callable = shutil.disk_usage, env: dict | None = None,
               is_dir: Callable[[Path], bool] | None = None) -> list[Check]:
    """Полный набор проверок T14.3. Каждая зависимость подставная для теста."""
    if image_present is None:
        from ..panel.panel_system import image_present as default_image_present
        image_present = default_image_present
    checks = [
        check_ollama(cfg.ollama.base_url, transport=transport),
        check_docker(docker_run),
        check_sandbox_image(cfg.sandbox.image, image_present=image_present),
        check_disk(cfg.root, disk_usage=disk_usage),
    ]
    if cfg.comfyui.enabled:
        checks.append(check_comfyui(cfg.comfyui.endpoint, transport=transport))
    checks.extend(check_project_paths(cfg.projects.allowed_roots, is_dir=is_dir))
    checks.append(check_telegram_token(enabled=cfg.telegram.enabled, env=env))
    return checks


def format_report(checks: list[Check]) -> str:
    lines = []
    for check in checks:
        mark = "✓" if check.ok else "✗"
        lines.append(f"{mark} {check.name}: {check.detail}" if check.detail else f"{mark} {check.name}")
    return "\n".join(lines)
