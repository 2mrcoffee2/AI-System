"""Загрузка разрешённых пакетов на хосте и установка из кэша без сети."""

from __future__ import annotations

import difflib
import json
from pathlib import Path
import re
import subprocess
import sys
import uuid

from pydantic import BaseModel, Field

from .config import Config
from .tools.base import Tool, ToolError, ToolRegistry
from .tools.sandbox import DockerExecutor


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
            result = subprocess.run(command, capture_output=True, text=True,
                                    errors="replace", timeout=timeout)
        except (FileNotFoundError, subprocess.TimeoutExpired) as error:
            raise ToolError(f"Не удалось подготовить зависимость: {type(error).__name__}") from error
        if result.returncode:
            raise ToolError(f"Подготовка зависимости завершилась с кодом {result.returncode}: "
                            + result.stderr[-500:])
        return result

    def request(self, args: DependencyArgs) -> str:
        name = self._check(args)
        cache = self.cache_root / args.ecosystem
        cache.mkdir(parents=True, exist_ok=True)
        if args.ecosystem == "python":
            self._run([sys.executable, "-m", "pip", "download", "--only-binary=:all:",
                       "--dest", str(cache), f"{name}=={args.version}"])
            install = ["python", "-m", "pip", "install", "--no-index", "--find-links", "/wheelhouse",
                       "--target", "/work/.agentos-deps", f"{name}=={args.version}"]
        else:
            result = self._run(["npm", "pack", "--ignore-scripts", "--json", "--pack-destination",
                                str(cache), f"{name}@{args.version}"])
            try:
                filename = json.loads(result.stdout)[0]["filename"]
            except (ValueError, KeyError, IndexError, TypeError) as error:
                raise ToolError("npm не вернул имя архива пакета") from error
            archive = (cache / filename).resolve()
            if archive.parent != cache or archive.suffix != ".tgz" or not archive.is_file():
                raise ToolError("npm вернул недопустимый путь архива")
            install = ["npm", "install", "--offline", "--ignore-scripts", "--prefix",
                       "/work/.agentos-node", "/wheelhouse/" + filename]
        command = self.executor.build_command("", f"agentos-dependency-{uuid.uuid4().hex[:8]}",
                                              readonly_mounts=[(cache, "/wheelhouse")],
                                              executable=install)
        self._run(command)
        return f"Установлен {args.ecosystem}-пакет {name} версии {args.version} из локального кэша"


def register_dependency_tool(registry: ToolRegistry, broker: DependencyBroker) -> None:
    registry.register(Tool("request_dependency",
                           "Загрузить разрешённую точную версию пакета на хосте и установить в Docker без сети.",
                           DependencyArgs, broker.request, risky=True))
