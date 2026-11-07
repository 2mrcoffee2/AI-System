"""Цикл создания сгенерированного инструмента с тестами и статической проверкой."""

from __future__ import annotations

import ast
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
import shutil
import tempfile

import yaml

from .forge import ToolManifest
from .generated_registry import GeneratedRegistry
from .tools import DockerExecutor, Workspace
from .tools.base import ToolError


BANNED_IMPORTS = {"subprocess", "socket", "requests", "httpx", "urllib", "ftplib",
                  "smtplib", "ctypes", "importlib", "pickle", "marshal", "os"}
BANNED_CALLS = {"eval", "exec", "compile", "__import__"}


def scan_generated_source(source: str) -> None:
    """Отклонить опасные импорты и динамическое выполнение до запуска в Docker."""
    try:
        tree = ast.parse(source)
    except SyntaxError as error:
        raise ToolError(f"Синтаксическая ошибка сгенерированного кода: {error}") from error
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name.split(".")[0] for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [(node.module or "").split(".")[0]]
        else:
            names = []
        if any(name in BANNED_IMPORTS for name in names):
            raise ToolError(f"Запрещённый импорт в строке {node.lineno}")
        if isinstance(node, ast.Call):
            name = node.func.id if isinstance(node.func, ast.Name) else ""
            if name in BANNED_CALLS:
                raise ToolError(f"Запрещённый вызов {name} в строке {node.lineno}")
            if isinstance(node.func, ast.Attribute) and node.func.attr in {"system", "popen"}:
                raise ToolError(f"Запрещённый вызов в строке {node.lineno}")


@dataclass(frozen=True)
class ForgeResult:
    manifest: ToolManifest
    reused: bool
    events: list[str]


class ToolForge:
    def __init__(self, registry: GeneratedRegistry, workspace: Workspace, sandbox_cfg,
                 executor_factory: Callable = DockerExecutor):
        self.registry = registry
        self.workspace = workspace
        self.sandbox_cfg = sandbox_cfg
        self.executor_factory = executor_factory

    def create(self, manifest: ToolManifest, test_writer: Callable[[ToolManifest], str],
               implementation_writer: Callable[[ToolManifest, str], str],
               critic: Callable[[Path], bool]) -> ForgeResult:
        if manifest.status != "experimental":
            raise ToolError("Новый инструмент может иметь только статус experimental")
        events = ["search"]
        for existing in self.registry.search(manifest.description, top_k=8):
            if existing.name == manifest.name and existing.description == manifest.description:
                return ForgeResult(existing, True, events)
        target = self.registry.directory / manifest.name
        if target.exists():
            raise ToolError("Инструмент с таким именем уже существует")
        events.append("spec")
        with tempfile.TemporaryDirectory(prefix="agentos-forge-") as directory:
            staged = Path(directory) / manifest.name
            (staged / "tests").mkdir(parents=True)
            tests = test_writer(manifest)
            scan_generated_source(tests)
            (staged / "tests" / "test_tool.py").write_text(tests, encoding="utf-8")
            events.append("tests")
            code = implementation_writer(manifest, tests)
            scan_generated_source(code)
            (staged / "main.py").write_text(code, encoding="utf-8")
            events.append("code")
            (staged / "manifest.yaml").write_text(
                yaml.safe_dump(manifest.model_dump(), allow_unicode=True, sort_keys=False),
                encoding="utf-8")
            events.append("security")
            executor = self.executor_factory(self.workspace, self.sandbox_cfg.image,
                                             self.sandbox_cfg.memory, self.sandbox_cfg.cpus, False)
            result = executor.run_tool_tests(staged, self.sandbox_cfg.max_timeout_s)
            if result.exit_code != 0 or result.timed_out:
                raise ToolError(f"Тесты инструмента не прошли: {result.stderr[:400] or result.stdout[:400]}")
            events.append("verify")
            if not critic(staged):
                raise ToolError("Critic отклонил инструмент")
            events.append("critic")
            shutil.move(str(staged), str(target))
        self.registry.register(target)
        events.append("register")
        return ForgeResult(manifest, False, events)
