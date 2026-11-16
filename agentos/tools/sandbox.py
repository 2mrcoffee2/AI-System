"""Выполнение команд: Docker-песочница (по умолчанию) или локально (без изоляции).

Docker-контейнер: сеть выключена, лимиты памяти/CPU/процессов, без привилегий, смонтирована
только рабочая папка задачи, процессы идут от вашего uid (файлы остаются вашими).
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, Field

from .base import Tool, ToolError, ToolRegistry
from .workspace import Workspace


@dataclass
class ExecResult:
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False

    def format(self, timeout_s: int) -> str:
        if self.timed_out:
            head = f"ТАЙМ-АУТ: команда убита через {timeout_s} с."
        else:
            head = f"код возврата: {self.exit_code}"
        parts = [head]
        if self.stdout.strip():
            parts.append("--- stdout ---\n" + self.stdout.rstrip())
        if self.stderr.strip():
            parts.append("--- stderr ---\n" + self.stderr.rstrip())
        if not self.stdout.strip() and not self.stderr.strip():
            parts.append("(вывода нет)")
        return "\n".join(parts)


class Executor:
    def run(self, cmd: str, timeout_s: int) -> ExecResult:  # pragma: no cover - интерфейс
        raise NotImplementedError


class LocalExecutor(Executor):
    """БЕЗ ИЗОЛЯЦИИ: команда может сделать с вашей системой что угодно. Только для отладки."""

    def __init__(self, ws: Workspace):
        self.ws = ws

    def run(self, cmd: str, timeout_s: int) -> ExecResult:
        self.ws.assert_no_secrets()
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        if os.name == "nt":
            env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
        proc = subprocess.Popen(
            cmd if os.name == "nt" else ["bash", "-c", cmd], shell=os.name == "nt",
            cwd=self.ws.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", start_new_session=True,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
            env=env,
        )
        try:
            out, err = proc.communicate(timeout=timeout_s)
            return ExecResult(proc.returncode, out, err)
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                               capture_output=True, check=False)
            else:
                os.killpg(proc.pid, signal.SIGKILL)  # убиваем всю группу, включая дочерние процессы
            out, err = proc.communicate()
            return ExecResult(-9, out or "", err or "", timed_out=True)


class DockerExecutor(Executor):
    def __init__(self, ws: Workspace, image: str, memory: str = "2g", cpus: float = 2.0,
                 allow_network: bool = False, *, read_only_workspace: bool = False):
        self.ws, self.image, self.memory, self.cpus, self.allow_network = ws, image, memory, cpus, allow_network
        self.read_only_workspace = read_only_workspace

    def build_command(self, cmd: str, name: str, *,
                      readonly_mounts: list[tuple[Path, str]] | None = None,
                      executable: list[str] | None = None,
                      mount_workspace: bool = True) -> list[str]:
        args = [
            "docker", "run", "--rm", "--pull=never", "--name", name,
            "--memory", self.memory, "--cpus", str(self.cpus), "--pids-limit", "256",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--read-only", "--tmpfs", "/tmp:rw,exec,nosuid,size=512m", "--ulimit", "nofile=1024",
            "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-e", "PYTHONPATH=/work/.agentos-deps",
            "-e", "NODE_PATH=/work/.agentos-node/node_modules",
            "--user", f"{os.getuid()}:{os.getgid()}" if os.name != "nt" else "1000:1000",
            "-e", "HOME=/tmp",
            "-w", "/work",
        ]
        if mount_workspace:
            mode = ":ro" if self.read_only_workspace else ""
            args += ["-v", f"{self.ws.root}:/work{mode}"]
        if self.read_only_workspace:
            args += ["-e", "RUFF_CACHE_DIR=/tmp/ruff", "-e", "MYPY_CACHE_DIR=/tmp/mypy",
                     "-e", "PYTEST_ADDOPTS=-p no:cacheprovider"]
        if not self.allow_network:
            args += ["--network", "none"]
        for source, target in readonly_mounts or []:
            args += ["-v", f"{source}:{target}:ro"]
        return args + [self.image, *(executable or ["bash", "-c", cmd])]

    def run_tool_json(self, tool_root: Path, input_json: str, timeout_s: int,
                      allowed_files: list[str] | None = None) -> ExecResult:
        """Передать JSON инструменту в stdin; Python исполняется только в Docker."""
        root = tool_root.resolve()
        if (self.allow_network or root == self.ws.root or self.ws.root in root.parents
                or root in self.ws.root.parents):
            raise ToolError("Сгенерированный инструмент требует отдельный каталог и Docker без сети.")
        with tempfile.TemporaryDirectory(prefix="agentos-tool-input-") as directory:
            staged = Path(directory)
            for relative in allowed_files or []:
                source = self.ws.resolve(relative)
                if not source.exists():
                    raise ToolError(f"Разрешённый файл не найден: {relative}")
                files = source.rglob("*") if source.is_dir() else [source]
                for file in files:
                    if not file.is_file() or file.is_symlink():
                        continue
                    path = file.relative_to(self.ws.root).as_posix()
                    try:
                        self.ws.resolve(path)
                    except ToolError:
                        continue
                    target = staged / path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with self.ws.open_file(path, "rb") as source, target.open("wb") as destination:
                        shutil.copyfileobj(source, destination)
            name = f"agentos-tool-{uuid.uuid4().hex[:8]}"
            command = self.build_command("", name,
                                         readonly_mounts=[(root, "/tool"), (staged, "/work")],
                                         executable=["python", "/tool/main.py"],
                                         mount_workspace=False)
            try:
                result = subprocess.run(command, input=input_json, capture_output=True,
                                        text=True, errors="replace", timeout=timeout_s, check=False)
            except subprocess.TimeoutExpired as error:
                subprocess.run(["docker", "kill", name], capture_output=True, check=False)
                return ExecResult(-9, _txt(error.stdout), _txt(error.stderr), timed_out=True)
            except FileNotFoundError as error:
                raise ToolError("Docker не найден.") from error
        if result.returncode == 125:
            raise ToolError(f"Docker не смог запустить инструмент: {result.stderr[:400]}")
        return ExecResult(result.returncode, result.stdout, result.stderr)

    def run_tool_tests(self, tool_root: Path, timeout_s: int) -> ExecResult:
        """Проверить сгенерированный код внутри Docker без монтирования проекта."""
        if self.allow_network:
            raise ToolError("Тесты инструмента требуют Docker без сети.")
        with tempfile.TemporaryDirectory(prefix="agentos-tool-test-") as directory:
            name = f"agentos-tool-test-{uuid.uuid4().hex[:8]}"
            command = self.build_command("", name,
                                         readonly_mounts=[(tool_root.resolve(), "/tool"),
                                                          (Path(directory), "/work")],
                                         executable=["python", "-m", "pytest", "-q",
                                                     "-p", "no:cacheprovider", "/tool/tests"],
                                         mount_workspace=False)
            try:
                result = subprocess.run(command, capture_output=True, text=True,
                                        errors="replace", timeout=timeout_s, check=False)
            except subprocess.TimeoutExpired as error:
                subprocess.run(["docker", "kill", name], capture_output=True, check=False)
                return ExecResult(-9, _txt(error.stdout), _txt(error.stderr), timed_out=True)
        return ExecResult(result.returncode, result.stdout, result.stderr)

    def run(self, cmd: str, timeout_s: int) -> ExecResult:
        self.ws.assert_no_secrets(reject_git=self.read_only_workspace)
        name = f"agentos-{uuid.uuid4().hex[:8]}"
        try:
            p = subprocess.run(
                self.build_command(cmd, name), capture_output=True, text=True, errors="replace",
                timeout=timeout_s, check=False,
            )
        except FileNotFoundError as e:
            raise ToolError("Docker не найден. Установите Docker в WSL (см. README) или смените sandbox.mode.") from e
        except subprocess.TimeoutExpired as e:
            subprocess.run(["docker", "kill", name], capture_output=True, check=False)
            return ExecResult(-9, _txt(e.stdout), _txt(e.stderr), timed_out=True)
        if p.returncode == 125:
            if "Unable to find image" in p.stderr or "No such image" in p.stderr:
                raise ToolError(f"Образ '{self.image}' не найден. Соберите его: agentos sandbox build")
            raise ToolError(f"Docker не смог запустить контейнер: {p.stderr.strip()[:400]}")
        return ExecResult(p.returncode, p.stdout, p.stderr)


def image_for_stack(stack: str, python_image: str = "agentos-sandbox:py") -> str:
    """Выбрать образ по стеку спецификации без выполнения входного текста."""
    text = stack.lower()
    if any(word in text for word in ("3d", "blender", "openscad", "cadquery")):
        return "agentos-sandbox:3d"
    if any(word in text for word in ("node", "javascript", "typescript", "react", "express")):
        return "agentos-sandbox:node"
    if any(word in text for word in ("c++", "c/c++", "cmake", "rust", "build-tools")):
        return "agentos-sandbox:build-tools"
    return python_image


def _txt(x) -> str:
    if x is None:
        return ""
    return x.decode("utf-8", "replace") if isinstance(x, bytes) else x


class RunCommandArgs(BaseModel):
    cmd: str = Field(description="Команда оболочки песочницы, выполняется в корне проекта (например: python -m pytest -q)")
    timeout_s: int | None = Field(None, ge=1, description="Тайм-аут в секундах (по умолчанию из настроек)")


def register_shell_tools(reg: ToolRegistry, executor: Executor, default_timeout_s: int = 120,
                         max_timeout_s: int = 1800) -> None:
    def run_command(a: RunCommandArgs) -> str:
        timeout = min(a.timeout_s or default_timeout_s, max_timeout_s)
        return executor.run(a.cmd, timeout).format(timeout)

    reg.register(Tool(
        "run_command",
        "Выполнить команду в песочнице в корне проекта: запуск скриптов, тестов, линтеров. Сеть выключена.",
        RunCommandArgs, run_command, risky=True,
    ))
