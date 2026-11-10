"""Git-снапшоты рабочей папки, хранимые вне монтируемого в Docker дерева."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from pathlib import Path

from pydantic import BaseModel, Field

from .base import Tool, ToolError, ToolRegistry
from .workspace import Workspace

_REF_RE = re.compile(r"^(?:[0-9a-fA-F]{4,40}|HEAD(?:~\d{1,3})?)$")


class Snapshots:
    def __init__(self, ws: Workspace, git_dir: str | Path | None = None):
        self.ws = ws
        if git_dir is None:
            digest = hashlib.sha256(os.fsencode(ws.root)).hexdigest()[:24]
            git_dir = ws.root.parent / ".snapshots" / (digest + ".git")
        self.git_dir = Path(git_dir).resolve()
        if self.git_dir == ws.root or ws.root in self.git_dir.parents:
            raise ToolError("Каталог снапшотов должен находиться вне рабочей папки.")

    def _git(self, *args: str) -> str:
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_COMMIT_ENCODING": "UTF-8"}
        cmd = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
               "--git-dir=" + str(self.git_dir), "--work-tree=" + str(self.ws.root), *args]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=False,
                               errors="replace", timeout=60, env=env)
        except FileNotFoundError as e:
            raise ToolError("git не установлен (sudo apt install git).") from e
        if p.returncode != 0:
            raise ToolError(f"git {args[:2]}: {(p.stderr or p.stdout).strip()[:400]}")
        return p.stdout

    def ensure_repo(self) -> None:
        if self.git_dir.is_dir():
            return
        self.git_dir.parent.mkdir(parents=True, exist_ok=True)
        try:
            p = subprocess.run(["git", "init", "-q", "--bare", str(self.git_dir)],
                               capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)
        except FileNotFoundError as e:
            raise ToolError("git не установлен (sudo apt install git).") from e
        if p.returncode != 0:
            raise ToolError(f"Не удалось создать каталог снапшотов: {p.stderr.strip()[:400]}")
        for key, value in (("user.name", "agentos"), ("user.email", "agentos@localhost"),
                           ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
            self._git("config", key, value)
        self._git("commit", "-q", "--allow-empty", "-m", "начало задачи")

    def snapshot(self, label: str) -> str | None:
        """Коммит всех допустимых изменений; чужой .git не читается."""
        self.ensure_repo()
        self._git("add", "-A", "--", ".", ":(exclude).git", ":(exclude).git/**", ":(exclude,glob)**/.env*")
        if not self._git("status", "--porcelain", "--untracked-files=no").strip():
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
        self._git("add", "-A", "--", ".", ":(exclude).git", ":(exclude).git/**", ":(exclude,glob)**/.env*")
        return self._git("diff", "--cached", "--no-color", ref).strip()

    def changed_paths(self, ref: str = "HEAD") -> list[str]:
        """Список изменённых путей с момента снапшота для обновления индекса."""
        self._check_ref(ref)
        self.ensure_repo()
        self._git("add", "-A", "--", ".", ":(exclude).git", ":(exclude).git/**", ":(exclude,glob)**/.env*")
        return [path for path in self._git("diff", "--cached", "--name-only", "-z", ref).split("\0") if path]

    def rollback(self, ref: str) -> None:
        """Откатить снимок, сохранив чужой каталог .git рабочей папки."""
        self._check_ref(ref)
        self.ensure_repo()
        self._git("reset", "-q", "--hard", ref)
        self._git("clean", "-fdq", "-e", ".git", "-e", ".env", "-e", ".env.*", "-e", "**/.env*")

    @staticmethod
    def _check_ref(ref: str) -> None:
        if not _REF_RE.match(ref):
            raise ToolError(f"Недопустимая ссылка {ref}: нужен хеш коммита или HEAD~N.")


class GitLogArgs(BaseModel):
    n: int = Field(10, ge=1, le=100, description="Сколько последних снапшотов показать")


class GitDiffArgs(BaseModel):
    ref: str = Field("HEAD", description="С чем сравнить: HEAD, HEAD~1 или хеш снапшота")


def register_git_tools(reg: ToolRegistry, snaps: Snapshots) -> None:
    reg.register(Tool("git_log", "Список снапшотов этой задачи.", GitLogArgs,
                      lambda a: snaps.log(a.n) or "(снапшотов нет)"))
    reg.register(Tool("git_diff", "Изменения проекта с момента снапшота.", GitDiffArgs,
                      lambda a: snaps.diff_since(a.ref) or "Изменений нет."))
