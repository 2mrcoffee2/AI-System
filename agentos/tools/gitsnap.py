"""Git-снапшоты рабочей папки задачи: после каждого шага фиксируем состояние, при провале откатываем.

Это отдельный git внутри рабочей папки задачи, он не трогает ваши настоящие репозитории.
Снапшоты и откат делает оркестратор (код), модели получают только чтение (git_log, git_diff).
"""

from __future__ import annotations

import os
import re
import subprocess

from pydantic import BaseModel, Field

from .base import Tool, ToolError, ToolRegistry
from .workspace import Workspace

_REF_RE = re.compile(r"^(?:[0-9a-fA-F]{4,40}|HEAD(?:~\d{1,3})?)$")


class Snapshots:
    def __init__(self, ws: Workspace):
        self.ws = ws

    def _git(self, *args: str) -> str:
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
        try:
            p = subprocess.run(
                ["git", "-C", str(self.ws.root), *args], capture_output=True, text=True,
                errors="replace", timeout=60, env=env,
            )
        except FileNotFoundError as e:
            raise ToolError("git не установлен (sudo apt install git).") from e
        if p.returncode != 0:
            raise ToolError(f"git {' '.join(args[:2])}: {(p.stderr or p.stdout).strip()[:400]}")
        return p.stdout

    def ensure_repo(self) -> None:
        if (self.ws.root / ".git").exists():
            return
        self._git("init", "-q")
        for k, v in (("user.name", "agentos"), ("user.email", "agentos@localhost"),
                     ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
            self._git("config", k, v)
        self._git("commit", "-q", "--allow-empty", "-m", "начало задачи")

    def snapshot(self, label: str) -> str | None:
        """Коммит всех изменений. Возвращает короткий хеш или None, если менять было нечего."""
        self.ensure_repo()
        self._git("add", "-A")
        if not self._git("status", "--porcelain").strip():
            return None
        self._git("commit", "-q", "-m", label)
        return self._git("rev-parse", "--short", "HEAD").strip()

    def head(self) -> str:
        self.ensure_repo()
        return self._git("rev-parse", "--short", "HEAD").strip()

    def log(self, n: int = 10) -> str:
        self.ensure_repo()
        return self._git("log", f"-{int(n)}", "--pretty=format:%h %s").strip()

    def diff_since(self, ref: str = "HEAD") -> str:
        self._check_ref(ref)
        self.ensure_repo()
        self._git("add", "-A")
        return self._git("diff", "--cached", "--no-color", ref).strip()

    def rollback(self, ref: str) -> None:
        """Вернуть папку к снапшоту: правки откатываются, новые файлы удаляются."""
        self._check_ref(ref)
        self.ensure_repo()
        self._git("reset", "-q", "--hard", ref)
        self._git("clean", "-fdq")

    @staticmethod
    def _check_ref(ref: str) -> None:
        if not _REF_RE.match(ref):
            raise ToolError(f"Недопустимая ссылка '{ref}': нужен хеш коммита или HEAD~N.")


class GitLogArgs(BaseModel):
    n: int = Field(10, ge=1, le=100, description="Сколько последних снапшотов показать")


class GitDiffArgs(BaseModel):
    ref: str = Field("HEAD", description="С чем сравнить: HEAD, HEAD~1 или хеш снапшота")


def register_git_tools(reg: ToolRegistry, snaps: Snapshots) -> None:
    reg.register(Tool("git_log", "Список снапшотов (шагов) этой задачи.", GitLogArgs,
                      lambda a: snaps.log(a.n) or "(снапшотов нет)"))
    reg.register(Tool("git_diff", "Что изменилось в проекте с момента снапшота.", GitDiffArgs,
                      lambda a: snaps.diff_since(a.ref) or "Изменений нет."))
