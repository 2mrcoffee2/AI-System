"""Загрузка разрешённых пакетов на хосте и установка из кэша без сети."""

from __future__ import annotations

import difflib
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from pydantic import BaseModel, Field

from ..core.config import Config
from ..tools.base import Tool, ToolError, ToolRegistry
from ..tools.sandbox import DockerExecutor


class DependencyArgs(BaseModel):
    ecosystem: str = Field(pattern="^(python|npm)$")
    name: str = Field(min_length=1, max_length=100)
    version: str = Field(min_length=1, max_length=40)


def _normal_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.lower())


class DependencyBroker:
    def __init__(self, cfg: Config, executor: DockerExecutor, cache_root: str | Path):
        if executor.allow_network:
            raise ToolError("Брокер зависимостей требует Docker без сети")
        self.cfg = cfg
        self.executor = executor
        self.cache_root = Path(cache_root).expanduser().resolve()
        if (self.executor.ws.root == self.cache_root
                or self.executor.ws.root in self.cache_root.parents
                or self.cache_root in self.executor.ws.root.parents):
            raise ToolError("Кэш зависимостей должен быть вне рабочей папки")

    def _check(self, args: DependencyArgs) -> str:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", args.name):
            raise ToolError("Недопустимое имя пакета")
        if not re.fullmatch(r"[0-9][A-Za-z0-9.+-]{0,39}", args.version):
            raise ToolError("Нужна точная версия пакета без диапазона")
        allowed = self.cfg.dependencies.python if args.ecosystem == "python" else self.cfg.dependencies.npm
        normalized = {_normal_name(item): item for item in allowed}
        name = _normal_name(args.name)
        if name not in normalized:
            suggestion = difflib.get_close_matches(name, normalized, n=1, cutoff=0.65)
            hint = f" Возможно, имелось в виду {normalized[suggestion[0]]}." if suggestion else ""
            raise ToolError("Пакет не входит в список разрешённых." + hint)
        return normalized[name]

    def _run(self, command: list[str], timeout: int = 180) -> subprocess.CompletedProcess:
        try:
            result = subprocess.run(command, capture_output=True, text=True, check=False,
                                    errors="replace", timeout=timeout)
        except (FileNotFoundError, subprocess.TimeoutExpired) as error:
            raise ToolError(f"Не удалось подготовить зависимость: {type(error).__name__}") from error
        if result.returncode:
            raise ToolError(f"Подготовка зависимости завершилась с кодом {result.returncode}: "
                            + result.stderr[-500:])
        return result

    def _download_python(self, cache: Path, name: str, version: str) -> None:
        self._run([sys.executable, "-m", "pip", "download", "--only-binary=:all:",
                   "--dest", str(cache), f"{name}=={version}"])

    def request(self, args: DependencyArgs) -> str:
        name = self._check(args)
        cache = self.cache_root / args.ecosystem
        cache.mkdir(parents=True, exist_ok=True)
        offline = False
        if args.ecosystem == "python":
            # T19.4: колесо уже в кэше — сначала установка без обращения к индексу пакетов.
            offline = cached_wheel(cache, name, args.version) is not None
            if not offline:
                self._download_python(cache, name, args.version)
            install = ["python", "-m", "pip", "install", "--no-index", "--find-links", "/wheelhouse",
                       "--target", "/work/.agentos-deps", f"{name}=={args.version}"]
            mounts = [(cache, "/wheelhouse")]
        else:
            with tempfile.TemporaryDirectory(prefix="agentos-npm-download-") as directory:
                self._run(["npm", "install", "--ignore-scripts", "--no-audit", "--no-fund",
                           "--prefix", directory, "--cache", str(cache),
                           f"{name}@{args.version}"], timeout=300)
                lock_path = Path(directory) / "package-lock.json"
                if not lock_path.is_file():
                    raise ToolError("npm не создал lock-файл зависимостей")
                lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
                locked = {key: {"version": value.get("version"), "integrity": value.get("integrity")}
                          for key, value in lock_data.get("packages", {}).items() if key}
            install = ["npm", "install", "--offline", "--ignore-scripts", "--prefix",
                       "/work/.agentos-node", "--cache", "/npmcache", "--no-audit", "--no-fund",
                       f"{name}@{args.version}"]
            mounts = [(cache, "/npmcache")]
        command = self.executor.build_command("", f"agentos-dependency-{uuid.uuid4().hex[:8]}",
                                              readonly_mounts=mounts,
                                              executable=install)
        try:
            self._run(command)
        except ToolError:
            if not offline:
                raise
            # В кэше не хватило зависимостей пакета: докачать на хосте и повторить установку.
            self._download_python(cache, name, args.version)
            self._run(command)
        if args.ecosystem == "python":
            locked = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                      for path in sorted(cache.glob("*.whl")) if path.is_file()}
        lock_path = self.executor.ws.resolve("dependencies.lock.json")
        existing = json.loads(lock_path.read_text(encoding="utf-8")) if lock_path.is_file() else {}
        existing[f"{args.ecosystem}:{name}"] = {"version": args.version, "packages": locked}
        lock_path.write_text(json.dumps(existing, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8", newline="\n")
        return f"Установлен {args.ecosystem}-пакет {name} версии {args.version} из локального кэша"


def cached_wheel(cache: Path, name: str, version: str) -> Path | None:
    """Колесо пакета точной версии в кэше (имя в колесе нормализуется через «_»)."""
    stem = re.sub(r"[-_.]+", "_", name).lower()
    for path in cache.glob("*.whl"):
        parts = path.name.split("-")
        if len(parts) >= 3 and re.sub(r"[-_.]+", "_", parts[0]).lower() == stem and parts[1] == version:
            return path
    return None


def register_dependency_tool(registry: ToolRegistry, broker: DependencyBroker) -> None:
    registry.register(Tool("request_dependency",
                           "Загрузить разрешённую точную версию пакета на хосте и установить в Docker без сети.",
                           DependencyArgs, broker.request, risky=True))
