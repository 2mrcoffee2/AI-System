"""Стек Unity: ссылочные сборки, монтирование только для чтения, шаблон проекта.

Agent-OS не запускает Unity Editor и Windows-программы. Скрипты компилируются
в контейнере agentos-sandbox:dotnet (sandbox/dotnet/agentos-unity-check)
против каталога Unity человека или против упрощённых заглушек Agent-OS.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .paths import ProjectPathError, to_wsl_path

MOUNT_TARGET = "/unity-managed"
STUBS = "stubs"
UNITY = "unity"


@dataclass(frozen=True)
class References:
    source: str            # unity | stubs
    detail: str            # почему выбран источник (без секретов)
    path: Path | None = None
    configured: bool = False

    @property
    def title(self) -> str:
        return ("каталог Unity человека (только чтение)" if self.source == UNITY
                else "упрощённые заглушки UnityEngine Agent-OS")

    def status(self) -> dict:
        """Состояние для раздела «Система» и API: без полного пути."""
        return {"source": self.source, "title": self.title, "detail": self.detail,
                "configured": self.configured, "game_behavior_checked": False}


def resolve(cfg, data_dir: str | Path | None = None) -> References:
    """Выбрать источник ссылочных сборок; каталог Unity — только по явному разрешению конфига."""
    unity = cfg.unity
    if not unity.managed_path:
        return References(STUBS, "unity.managed_path не задан в config.local.yaml")
    if not unity.allow_mount:
        return References(STUBS, "каталог задан, но unity.allow_mount: false", configured=True)
    try:
        path = validate_managed_path(unity.managed_path, unity.allowed_roots, repo_root=cfg.root,
                                     data_dir=data_dir)
    except ProjectPathError as error:
        return References(STUBS, f"каталог Unity отклонён: {error}", configured=True)
    return References(UNITY, "каталог Unity разрешён в конфиге", path, configured=True)


def validate_managed_path(raw: str, allowed_roots: list[str], *, repo_root=None, data_dir=None) -> Path:
    """Проверить каталог ссылочных сборок так же строго, как путь проекта."""
    path = to_wsl_path(raw, repo_root=repo_root, data_dir=data_dir, unity_install=True)
    roots = []
    for value in allowed_roots:
        try:
            roots.append(to_wsl_path(value, repo_root=repo_root, data_dir=data_dir, unity_install=True))
        except ProjectPathError:
            continue
    if not any(root == path or root in path.parents for root in roots):
        raise ProjectPathError("Каталог Unity вне unity.allowed_roots")
    if not path.is_dir():
        raise ProjectPathError("Каталог Unity не найден")
    dlls = [item for item in path.iterdir() if item.suffix.casefold() == ".dll"]
    if any(item.is_symlink() for item in dlls) or not any(item.name.casefold() == "unityengine.dll"
                                                          or item.name.casefold().startswith("unityengine.")
                                                          for item in dlls):
        raise ProjectPathError("В каталоге нет UnityEngine*.dll или есть символические ссылки")
    return path


def mounts(references: References) -> list[tuple[Path, str]]:
    """Монтирование только каталога Unity и только для чтения; для заглушек ничего."""
    return [(references.path, MOUNT_TARGET)] if references.source == UNITY and references.path else []


def project_settings(version: str) -> str:
    """Строки .agentos/project.yaml для Unity-проекта (дописываются к общим настройкам)."""
    return (f"stack: unity\nunity_version: {json.dumps(version)}\n"
            "input_system: old  # old | new | both: какой Input используют скрипты\n")


def template(name: str, version: str) -> dict[str, str]:
    """Каркас Unity-проекта: Assets/Scripts с .asmdef, manifest, настройки Agent-OS."""
    from .dotnet import identifier

    assembly = identifier(name) + ".Scripts"
    return {
        f"Assets/Scripts/{assembly}.asmdef": json.dumps({
            "name": assembly, "references": [], "includePlatforms": [], "excludePlatforms": [],
            "allowUnsafeCode": False, "autoReferenced": True}, ensure_ascii=False, indent=4) + "\n",
        "Assets/Scripts/Player/PlayerMover.cs": """using UnityEngine;

namespace Game.Player
{
    /// <summary>Пример скрипта: движение по осям Horizontal/Vertical.</summary>
    [RequireComponent(typeof(Rigidbody))]
    public sealed class PlayerMover : MonoBehaviour
    {
        [SerializeField, Min(0f)] private float speed = 5f;
        private Rigidbody body;
        private Vector3 input;

        private void Awake()
        {
            body = GetComponent<Rigidbody>();
        }

        private void Update()
        {
            input = new Vector3(Input.GetAxisRaw("Horizontal"), 0f, Input.GetAxisRaw("Vertical"));
        }

        private void FixedUpdate()
        {
            body.MovePosition(body.position + input.normalized * (speed * Time.fixedDeltaTime));
        }
    }
}
""",
        "Packages/manifest.json": json.dumps({"dependencies": {"com.unity.test-framework": "1.1.33"}},
                                             indent=2) + "\n",
        "README.md": f"# {name}\n\nUnity-проект Agent-OS. Скрипты в `Assets/Scripts`. Agent-OS проверяет только "
                     "компиляцию (без Unity); откройте папку в Unity Hub («Add project from disk») "
                     f"с версией {version}. Подробности: docs/UNITY.md.\n",
    }
