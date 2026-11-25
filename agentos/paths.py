"""Преобразование Windows-путей и защита от системных и чужих папок."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path


class ProjectPathError(ValueError):
    """Папку нельзя регистрировать как проект."""


class ProjectPathMissing(ProjectPathError):
    code = "project_path_missing"
    detail = "Папка проекта недоступна: проверьте, что диск подключён и путь существует"

    def __init__(self, reason: str | None = None):
        super().__init__(reason or self.detail)


def project_directory_available(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


_DRIVE = re.compile(r"^([A-Za-z]):[\\/](.*)$")
_RESERVED = re.compile(r"^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)", re.IGNORECASE)


def _parts(raw: str) -> list[str]:
    parts = [part for part in re.split(r"[\\/]+", raw) if part]
    if any(part in {".", ".."} or part.endswith((" ", "."))
           or part.casefold() == ".git" or part.casefold().startswith(".env")
           or any(char in part for char in ':<>|"?*\x00') or _RESERVED.match(part)
           for part in parts):
        raise ProjectPathError("Недопустимый компонент пути")
    return parts


def _reject_system(drive: str, parts: list[str], unity_install: bool = False) -> None:
    lowered = [part.casefold() for part in parts]
    if not parts:
        raise ProjectPathError("Корень диска нельзя выбрать как проект")
    if drive == "c":
        # Единственное исключение — каталог установки Unity для монтирования только на чтение.
        unity = (unity_install and len(lowered) >= 3 and lowered[0] in {"program files", "program files (x86)"}
                 and lowered[1] == "unity")
        if lowered[0] in {"windows", "program files", "program files (x86)", "programdata"} and not unity:
            raise ProjectPathError("Системная папка Windows запрещена")
        if len(lowered) >= 2 and lowered[0] == "users" and (len(lowered) == 2 or "appdata" in lowered[2:]):
            raise ProjectPathError("Домашняя или служебная папка пользователя запрещена")


def reject_redirects(path: Path) -> None:
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current = current / part
        if current.is_symlink():
            raise ProjectPathError("Символическая ссылка или junction в пути запрещены")
    if path.exists() and path.resolve() != path:
        raise ProjectPathError("Путь перенаправлен за пределы выбранной папки")


def to_wsl_path(raw: str, *, repo_root: str | Path | None = None,
                data_dir: str | Path | None = None, unity_install: bool = False) -> Path:
    """Преобразовать диск Windows или WSL UNC; сетевой UNC отвергнуть.

    unity_install разрешает только `Program Files\\Unity\\<подпапка>` для ссылочных
    сборок, которые монтируются только для чтения; остальные проверки как у проектов.
    """
    if not raw or "\x00" in raw:
        raise ProjectPathError("Пустой или недопустимый путь")
    value = raw.strip()
    match = _DRIVE.match(value)
    if match:
        drive = match.group(1).lower()
        parts = _parts(match.group(2))
        _reject_system(drive, parts, unity_install)
        fallback = Path("/mnt") / drive / Path(*parts)
        try:
            result = subprocess.run(["wslpath", "-u", value], capture_output=True,
                                    text=True, timeout=5, check=False)
            path = Path(result.stdout.strip()) if result.returncode == 0 else fallback
        except (FileNotFoundError, subprocess.TimeoutExpired):
            path = fallback
        if path != fallback and (Path("/mnt") / drive) not in path.parents:
            raise ProjectPathError("wslpath вернул путь вне выбранного диска")
    elif value.startswith(("\\\\wsl.localhost\\", "\\\\wsl$\\")):
        parts = _parts(value.lstrip("\\"))
        if (len(parts) < 5 or parts[0].casefold() not in {"wsl.localhost", "wsl$"}
                or parts[2].casefold() != "home"):
            raise ProjectPathError("Недопустимый WSL UNC-путь")
        path = Path("/") / Path(*parts[2:])
    elif value.startswith("\\\\"):
        raise ProjectPathError("Сетевые UNC-пути запрещены")
    elif value.startswith("/mnt/"):
        path = Path(value)
        parts = list(path.parts)
        if len(parts) < 4 or len(parts[2]) != 1:
            raise ProjectPathError("Нужна папка внутри диска Windows")
        _parts("/".join(parts[3:]))
        _reject_system(parts[2].lower(), parts[3:], unity_install)
    else:
        raise ProjectPathError("Нужен путь Windows вида D:\\Projects\\shop")
    if not path.is_absolute():
        raise ProjectPathError("Путь должен быть абсолютным")
    if (len(path.parts) >= 3 and path.parts[1] == "mnt" and len(path.parts[2]) == 1
            and os.name != "nt" and not (Path("/mnt") / path.parts[2]).is_mount()):
        raise ProjectPathMissing("Диск Windows не подключён к WSL")
    reject_redirects(path)
    for forbidden in (repo_root, data_dir):
        if forbidden is None:
            continue
        root = Path(forbidden).expanduser().resolve()
        if path == root or root in path.parents or path in root.parents:
            raise ProjectPathError("Папка Agent-OS и её родитель запрещены для проекта")
    return path


def to_windows_path(path: str | Path) -> str:
    """Вернуть путь диска Windows или WSL UNC для обычной WSL-папки."""
    value = Path(path).expanduser().absolute()
    parts = value.parts
    if len(parts) >= 4 and parts[1] == "mnt" and len(parts[2]) == 1:
        return parts[2].upper() + ":\\" + "\\".join(parts[3:])
    distro = os.environ.get("WSL_DISTRO_NAME", "Ubuntu-24.04")
    return "\\\\wsl.localhost\\" + distro + "\\" + "\\".join(parts[1:])
