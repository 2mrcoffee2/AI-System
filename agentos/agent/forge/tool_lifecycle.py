"""Повышение, отзыв и откат версий сгенерированных инструментов."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Callable
from pathlib import Path

import yaml

from ...core.state import Store
from ...tools.base import ToolError
from .forge import load_generated_tool
from .generated_registry import GeneratedRegistry

REF_RE = re.compile(r"^(?:[0-9a-fA-F]{4,40}|HEAD(?:~\d{1,3})?)$")


class ToolLifecycle:
    def __init__(self, registry: GeneratedRegistry, store: Store, repo_root: str | Path):
        self.registry = registry
        self.store = store
        self.repo_root = Path(repo_root).resolve()
        if self.registry.directory != self.repo_root / "tools" / "generated":
            raise ToolError("Реестр инструментов должен быть внутри репозитория")

    def record_use(self, name: str, success: bool) -> int:
        return self.store.record_generated_use(name, success)

    def _git(self, *args: str) -> None:
        command = ["git", "-C", str(self.repo_root), "-c", "core.hooksPath=/dev/null",
                   "-c", "core.fsmonitor=false", *args]
        result = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False,
                                env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        if result.returncode != 0:
            raise ToolError(f"Не удалось сохранить версию инструмента: {result.stderr[:400]}")

    def _commit(self, name: str, action: str) -> None:
        relative = f"tools/generated/{name}"
        self._git("add", "--", relative)
        self._git("commit", "--only", "-m", f"tool {name}: {action}", "--", relative)

    def _set_status(self, name: str, status: str) -> None:
        manifest = load_generated_tool(self.registry.directory / name)
        path = self.registry.directory / name / "manifest.yaml"
        original = path.read_text(encoding="utf-8")
        updated = manifest.model_copy(update={"status": status})
        path.write_text(yaml.safe_dump(updated.model_dump(), allow_unicode=True,
                                       sort_keys=False), encoding="utf-8")
        try:
            self._commit(name, status)
            self.registry.register(path.parent)
        except Exception:
            path.write_text(original, encoding="utf-8")
            self.registry.register(path.parent)
            raise

    def promote(self, name: str, confirm: Callable[[str], bool], min_successes: int = 3) -> None:
        if name in self.registry.unverified:
            raise ToolError(f"Инструмент не включён: {self.registry.unverified[name]}")
        manifest = self.registry.manifests.get(name)
        if manifest is None or manifest.status != "experimental":
            raise ToolError("Повысить можно только экспериментальный инструмент")
        if self.store.generated_successes(name) < min_successes:
            raise ToolError(f"Нужно минимум {min_successes} успешных использований")
        if not confirm(manifest.model_dump_json()):
            raise ToolError("Повышение не подтверждено человеком")
        self._set_status(name, "trusted")

    def revoke(self, name: str) -> None:
        """Отключить инструмент. Файлы и история версий остаются: завершённые задачи и их журнал не меняются."""
        if name not in self.registry.manifests and name not in self.registry.unverified:
            raise ToolError("Инструмент не найден")
        self._set_status(name, "revoked")

    def verify(self, name: str, forge) -> None:
        """Перепроверить инструмент (ToolForge.verify) и сохранить отпечаток отдельным коммитом."""
        verified = forge.verify(name)
        self._commit(name, f"проверен {verified.version}")

    def rollback(self, name: str, ref: str) -> None:
        if not REF_RE.fullmatch(ref) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", name):
            raise ToolError("Недопустимая ссылка или имя инструмента")
        relative = f"tools/generated/{name}"
        self._git("restore", f"--source={ref}", "--staged", "--worktree", "--", relative)
        self.registry.register(self.registry.directory / name)
        self._commit(name, f"откат к {ref}")
