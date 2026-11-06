"""Выполнение команд: Docker-песочница (по умолчанию) или локально (без изоляции).

Docker-контейнер: сеть выключена, лимиты памяти/CPU/процессов, без привилегий, смонтирована
только рабочая папка задачи, процессы идут от вашего uid (файлы остаются вашими).
"""

from __future__ import annotations

import os
import signal
import subprocess
import uuid
from dataclasses import dataclass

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
        proc = subprocess.Popen(
            ["bash", "-c", cmd], cwd=self.ws.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, errors="replace", start_new_session=True,
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
        )
        try:
            out, err = proc.communicate(timeout=timeout_s)
            return ExecResult(proc.returncode, out, err)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)  # убиваем всю группу, включая дочерние процессы
            out, err = proc.communicate()
            return ExecResult(-9, out or "", err or "", timed_out=True)


class DockerExecutor(Executor):
    def __init__(self, ws: Workspace, image: str, memory: str = "2g", cpus: float = 2.0,
                 allow_network: bool = False):
        self.ws, self.image, self.memory, self.cpus, self.allow_network = ws, image, memory, cpus, allow_network

    def build_command(self, cmd: str, name: str) -> list[str]:
        args = [
            "docker", "run", "--rm", "--name", name,
            "--memory", self.memory, "--cpus", str(self.cpus), "--pids-limit", "256",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--read-only", "--tmpfs", "/tmp:rw,exec,nosuid,size=512m", "--ulimit", "nofile=1024",
            "-e", "PYTHONDONTWRITEBYTECODE=1",
            "--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp",
            "-v", f"{self.ws.root}:/work", "-w", "/work",
        ]
        if not self.allow_network:
            args += ["--network", "none"]
        return args + [self.image, "bash", "-c", cmd]

    def run(self, cmd: str, timeout_s: int) -> ExecResult:
        name = f"agentos-{uuid.uuid4().hex[:8]}"
        try:
            p = subprocess.run(
                self.build_command(cmd, name), capture_output=True, text=True, errors="replace",
                timeout=timeout_s,
            )
        except FileNotFoundError as e:
            raise ToolError("Docker не найден. Установите Docker в WSL (см. README) или смените sandbox.mode.") from e
        except subprocess.TimeoutExpired as e:
            subprocess.run(["docker", "kill", name], capture_output=True)
            return ExecResult(-9, _txt(e.stdout), _txt(e.stderr), timed_out=True)
        if p.returncode == 125:
            if "Unable to find image" in p.stderr or "No such image" in p.stderr:
                raise ToolError(f"Образ '{self.image}' не найден. Соберите его: agentos sandbox build")
            raise ToolError(f"Docker не смог запустить контейнер: {p.stderr.strip()[:400]}")
        return ExecResult(p.returncode, p.stdout, p.stderr)


def _txt(x) -> str:
    if x is None:
        return ""
    return x.decode("utf-8", "replace") if isinstance(x, bytes) else x


class RunCommandArgs(BaseModel):
    cmd: str = Field(description="Команда bash, выполняется в корне проекта (например: python -m pytest -q)")
    timeout_s: int | None = Field(None, ge=1, description="Тайм-аут в секундах (по умолчанию из настроек)")


def register_shell_tools(reg: ToolRegistry, executor: Executor, default_timeout_s: int = 120,
                         max_timeout_s: int = 1800) -> None:
    def run_command(a: RunCommandArgs) -> str:
        timeout = min(a.timeout_s or default_timeout_s, max_timeout_s)
        return executor.run(a.cmd, timeout).format(timeout)

    reg.register(Tool(
        "run_command",
        "Выполнить команду bash в изолированной песочнице в корне проекта: запуск скриптов, тестов, линтеров. Сеть выключена.",
        RunCommandArgs, run_command, risky=True,
    ))
