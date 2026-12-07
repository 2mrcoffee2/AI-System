"""Цикл создания сгенерированного инструмента с тестами и статической проверкой."""

from __future__ import annotations

import ast
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import yaml

from ...tools import DockerExecutor, Workspace
from ...tools.base import ToolError
from .forge import ToolManifest, load_generated_tool, tool_digest
from .generated_registry import GeneratedRegistry

BANNED_IMPORTS = {"subprocess", "socket", "requests", "httpx", "urllib", "ftplib",
                  "smtplib", "ctypes", "importlib", "pickle", "marshal", "os"}
BANNED_CALLS = {"eval", "exec", "compile", "__import__"}
# T19.12: тесты инструмента запускают main.py отдельным процессом, как его вызывает Agent-OS
# (JSON в stdin, JSON из stdout). Тесты выполняются только в Docker без сети и без проекта,
# поэтому в них разрешён ровно один модуль сверх общего правила — subprocess. main.py — по-прежнему строго.
TEST_ALLOWED_IMPORTS = frozenset({"subprocess"})


def scan_generated_source(source: str, *, allowed: frozenset[str] = frozenset()) -> None:
    """Отклонить опасные импорты и динамическое выполнение до запуска в Docker."""
    try:
        tree = ast.parse(source)
    except SyntaxError as error:
        raise ToolError(f"Синтаксическая ошибка сгенерированного кода: {error}") from error
    banned = BANNED_IMPORTS - allowed
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name.split(".")[0] for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [(node.module or "").split(".")[0]]
        else:
            names = []
        if any(name in banned for name in names):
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
               critic: Callable[[Path], bool], *, confirm_limits: Callable[[ToolManifest], bool] | None = None) -> ForgeResult:
        if manifest.status != "experimental":
            raise ToolError("Новый инструмент может иметь только статус experimental")
        events = ["search"]
        for existing in self.registry.search(manifest.description, top_k=8):
            if existing.name == manifest.name and existing.description == manifest.description:
                return ForgeResult(existing, True, events)
        target = self.registry.directory / manifest.name
        if target.exists():
            raise ToolError("Инструмент с таким именем уже существует")
        manifest = manifest.model_copy(update={"approved_limits": None})
        if manifest.limits.extended:
            if confirm_limits is None or not confirm_limits(manifest.model_copy(deep=True)):
                raise ToolError("Повышенные лимиты требуют подтверждения человеком при создании инструмента")
            manifest = manifest.model_copy(update={"approved_limits": manifest.limits.model_copy(deep=True)})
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
            write_manifest(staged, manifest.model_copy(update={
                "verified_sha256": tool_digest(staged), "verified_version": manifest.version}))
            shutil.move(str(staged), str(target))
        self.registry.register(target)
        events.append("register")
        return ForgeResult(manifest, False, events)

    def verify(self, name: str) -> ToolManifest:
        """T19.12: перепроверить инструмент перед включением — анализ кода и тестов, тесты в Docker.

        Код изменился после прошлой проверки, а версия та же — отказ: сначала повысить version.
        """
        directory = self.registry.directory / name
        manifest = load_generated_tool(directory)
        if manifest.status == "revoked":
            raise ToolError("Отозванный инструмент не проверяется: сначала откатите или создайте новую версию")
        if manifest.limits.extended and manifest.limits != manifest.approved_limits:
            raise ToolError("Повышенные лимиты должны быть подтверждены при создании инструмента")
        digest = tool_digest(directory)
        if (manifest.verified_sha256 and manifest.verified_sha256 != digest
                and manifest.verified_version == manifest.version):
            raise ToolError(f"Код {name} изменён после проверки версии {manifest.version}: повысьте version")
        scan_generated_source((directory / "main.py").read_text(encoding="utf-8"))
        for test in sorted((directory / "tests").rglob("*.py")):
            scan_generated_source(test.read_text(encoding="utf-8"), allowed=TEST_ALLOWED_IMPORTS)
        executor = self.executor_factory(self.workspace, self.sandbox_cfg.image,
                                         self.sandbox_cfg.memory, self.sandbox_cfg.cpus, False)
        result = executor.run_tool_tests(directory, self.sandbox_cfg.max_timeout_s)
        if result.exit_code != 0 or result.timed_out:
            raise ToolError(f"Тесты инструмента не прошли: {result.stderr[:400] or result.stdout[:400]}")
        verified = manifest.model_copy(update={"verified_sha256": digest, "verified_version": manifest.version})
        write_manifest(directory, verified)
        self.registry.register(directory)
        return verified


def write_manifest(directory: Path, manifest: ToolManifest) -> None:
    (directory / "manifest.yaml").write_text(
        yaml.safe_dump(manifest.model_dump(), allow_unicode=True, sort_keys=False), encoding="utf-8", newline="\n")
