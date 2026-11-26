"""Git-снапшоты рабочей папки, хранимые вне монтируемого в Docker дерева."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import tempfile
from pathlib import Path

from pydantic import BaseModel, Field

from .base import Tool, ToolError, ToolRegistry
from .workspace import Workspace

_REF_RE = re.compile(r"^(?:[0-9a-fA-F]{4,40}|HEAD(?:~\d{1,3})?)$")
_PROTECTED = (":(exclude,icase,glob)**/.git", ":(exclude,icase,glob)**/.git/**",
              ":(exclude,icase,glob)**/.env*")

def _git_environment():
    """Личные фильтры Git и переменные индекса не участвуют в снапшотах."""
    return {**{key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
            "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_ATTR_NOSYSTEM": "1",
            "GIT_COMMIT_ENCODING": "UTF-8"}


class Snapshots:
    def __init__(self, ws: Workspace, git_dir: str | Path | None = None):
        self.ws = ws
        if git_dir is None:
            digest = hashlib.sha256(os.fsencode(ws.root)).hexdigest()[:24]
            git_dir = ws.root.parent / ".snapshots" / (digest + ".git")
        self.git_dir = Path(git_dir).resolve()
        if self.git_dir == ws.root or ws.root in self.git_dir.parents:
            raise ToolError("Каталог снапшотов должен находиться вне рабочей папки.")

    def _git(self, *args: str, output_limit: int | None = None) -> str:
        env = _git_environment()
        cmd = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
               "-c", "core.attributesFile=" + os.devnull,
               "--git-dir=" + str(self.git_dir), "--work-tree=" + str(self.ws.root), *args]
        try:
            if output_limit is None:
                p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=False,
                                   errors="replace", timeout=60, env=env)
                output = p.stdout
            else:
                with tempfile.TemporaryFile() as stdout:
                    p = subprocess.run(cmd, stdout=stdout, stderr=subprocess.PIPE, text=True,
                                       encoding="utf-8", errors="replace", timeout=15, check=False, env=env)
                    stdout.seek(0)
                    data = stdout.read(output_limit + 1)
                output = data[:output_limit].decode("utf-8", "replace")
                if len(data) > output_limit:
                    output += "\n[… вывод сокращён]"
        except FileNotFoundError as e:
            raise ToolError("git не установлен (sudo apt install git).") from e
        if p.returncode != 0:
            raise ToolError(f"git {args[:2]}: {(p.stderr or output).strip()[:400]}")
        return output

    def ensure_repo(self, *, capture_baseline: bool = False) -> None:
        if self.git_dir.is_dir():
            return
        self.git_dir.parent.mkdir(parents=True, exist_ok=True)
        try:
            p = subprocess.run(["git", "-c", "init.templateDir=", "init", "-q", "--bare", str(self.git_dir)],
                               capture_output=True, text=True, encoding="utf-8", timeout=60, check=False,
                               env=_git_environment())
        except FileNotFoundError as e:
            raise ToolError("git не установлен (sudo apt install git).") from e
        if p.returncode != 0:
            raise ToolError(f"Не удалось создать каталог снапшотов: {p.stderr.strip()[:400]}")
        for key, value in (("user.name", "agentos"), ("user.email", "agentos@localhost"),
                           ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
            self._git("config", key, value)
        self._git("commit", "-q", "--allow-empty", "-m", "начало задачи")
        if capture_baseline:
            self.snapshot("исходное состояние")
            self._git("update-ref", "refs/agentos/baseline", "HEAD")

    def baseline(self) -> str:
        """Снимок до изменений задачи, с поддержкой старых запусков."""
        refs = self._git("for-each-ref", "--format=%(objectname)", "refs/agentos/baseline")
        return refs.strip() or self._git("rev-list", "--max-parents=0", "HEAD").strip()

    def panel_result(self) -> dict:
        """Читать историю одной задачи, не обращаясь к текущим файлам проекта."""
        # У старых задач нет надёжного снимка входных файлов.
        if not self._git("for-each-ref", "--format=%(objectname)", "refs/agentos/baseline").strip():
            return {"diff": "", "report": None}
        before = self.baseline()
        head = self._git("rev-parse", "HEAD").strip()
        diff = self._git("diff", "--no-ext-diff", "--no-textconv", "--no-color",
                         before, head, output_limit=128_000)
        report = None
        if (self._git("diff", "--name-only", "--diff-filter=AM", before, head, "--", "REPORT.md").strip()
                and self._git("ls-tree", head, "REPORT.md").startswith(("100644 blob", "100755 blob"))):
            report = self._git("show", head + ":REPORT.md", output_limit=256_000)
        return {"diff": diff, "report": report}

    def matches_file(self, relative: str, data: bytes) -> bool:
        """Сверить байты обычного файла с последним сохранённым снимком."""
        entry = self._git("ls-tree", "HEAD", "--", relative).strip().split()
        if len(entry) != 4 or entry[:2] not in (["100644", "blob"], ["100755", "blob"]) or entry[3] != relative:
            return False
        algorithm = self._git("rev-parse", "--show-object-format").strip()
        if algorithm not in {"sha1", "sha256"}:
            return False
        digest = hashlib.new(algorithm, f"blob {len(data)}\0".encode("ascii"))
        digest.update(data)
        return digest.hexdigest() == entry[2]

    def snapshot(self, label: str) -> str | None:
        """Коммит всех допустимых изменений; чужой .git не читается."""
        self.ensure_repo()
        self._git("add", "-A", "--", ".", *_PROTECTED)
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
        self._git("add", "-A", "--", ".", *_PROTECTED)
        return self._git("diff", "--cached", "--no-color", ref).strip()

    def changed_paths(self, ref: str = "HEAD") -> list[str]:
        """Список изменённых путей с момента снапшота для обновления индекса."""
        self._check_ref(ref)
        self.ensure_repo()
        self._git("add", "-A", "--", ".", *_PROTECTED)
        return [path for path in self._git("diff", "--cached", "--name-only", "-z", ref).split("\0") if path]

    def rollback(self, ref: str) -> None:
        """Откатить снимок, сохранив чужой каталог .git рабочей папки."""
        self._check_ref(ref)
        self.ensure_repo()
        self._git("reset", "-q", "--hard", ref)
        self._git("clean", "-fdq", "-e", ".[gG][iI][tT]", "-e", ".[eE][nN][vV]*")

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
