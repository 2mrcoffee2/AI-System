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
import threading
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


def docker_command(args, timeout):
    """Синхронный вызов docker с чтением вывода; OSError, если демон не ответил."""
    result = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout, check=False)
    if result.returncode:
        raise OSError("Docker недоступен")
    return result.stdout


def image_present(name: str) -> bool:
    """Проверить, что образ собран, в том числе если имя задано по ID или digest."""
    try:
        docker_command(["image", "inspect", name], timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return True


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


WARM_PREFIX = "agentos-warm-"
# PID 1 тёплого контейнера: bash ждёт и подбирает осиротевшие процессы (иначе зомби съедят --pids-limit).
WARM_KEEPER = ["bash", "-c", "trap 'exit 0' TERM; while :; do sleep 3600 & wait $!; done"]
# Обёртка команды в тёплом контейнере: команда в своём bash, затем все оставшиеся процессы,
# кроме PID 1 и самой обёртки, завершаются, а /tmp очищается. Следующая команда видит то же,
# что увидела бы в новом контейнере. Текст команды передаётся аргументом $1, без подстановки.
WARM_WRAPPER = ('bash -c "$1"; rc=$?; '
                'for p in /proc/[0-9]*; do n=${p#/proc/}; '
                '[ "$n" = 1 ] || [ "$n" = "$$" ] || kill -9 "$n" 2>/dev/null; done; '
                'rm -rf /tmp/* /tmp/.[!.]* /tmp/..?* 2>/dev/null; exit $rc')


class DockerExecutor(Executor):
    def __init__(self, ws: Workspace, image: str, memory: str = "2g", cpus: float = 2.0,
                 allow_network: bool = False, *, read_only_workspace: bool = False,
                 readonly_mounts: list[tuple[Path, str]] | None = None, warm: bool = False):
        self.ws, self.image, self.memory, self.cpus, self.allow_network = ws, image, memory, cpus, allow_network
        self.read_only_workspace = read_only_workspace
        # Дополнительные каталоги только для чтения (ссылочные сборки Unity); задаёт код, не модель.
        self.readonly_mounts = list(readonly_mounts or [])
        # T19.4: один контейнер на задачу (docker run -d + docker exec) с теми же флагами.
        self.warm = warm
        self.warm_name: str | None = None
        self._warm_lock = threading.Lock()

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
        for source, target in [*self.readonly_mounts, *(readonly_mounts or [])]:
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
        if self.warm:
            return self._run_warm(cmd, timeout_s)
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
        self._raise_start_error(p)
        return ExecResult(p.returncode, p.stdout, p.stderr)

    def _raise_start_error(self, p: subprocess.CompletedProcess) -> None:
        if p.returncode == 125:
            if "Unable to find image" in p.stderr or "No such image" in p.stderr:
                raise ToolError(f"Образ '{self.image}' не найден. Соберите его: agentos sandbox build")
            raise ToolError(f"Docker не смог запустить контейнер: {p.stderr.strip()[:400]}")

    # ---------- T19.4: тёплый контейнер задачи ----------

    def warm_start_command(self, name: str) -> list[str]:
        """Та же команда, что у холодного запуска, но в фоне (-d) и с ожидающим PID 1."""
        command = self.build_command("", name, executable=WARM_KEEPER)
        return [*command[:2], "-d", *command[2:]]

    def warm_exec_command(self, cmd: str) -> list[str]:
        return ["docker", "exec", "-w", "/work", str(self.warm_name), "bash", "-c", WARM_WRAPPER, "agentos", cmd]

    def _start_warm(self) -> None:
        name = f"{WARM_PREFIX}{os.getpid()}-{uuid.uuid4().hex[:8]}"
        try:
            p = subprocess.run(self.warm_start_command(name), capture_output=True, text=True,
                               errors="replace", timeout=120, check=False)
        except FileNotFoundError as e:
            raise ToolError("Docker не найден. Установите Docker в WSL (см. README) или смените sandbox.mode.") from e
        except subprocess.TimeoutExpired as e:
            _remove_container(name)
            raise ToolError("Docker не запустил контейнер задачи за 120 с.") from e
        self._raise_start_error(p)
        if p.returncode:
            _remove_container(name)
            raise ToolError(f"Docker не смог запустить контейнер: {p.stderr.strip()[:400]}")
        self.warm_name = name

    def _run_warm(self, cmd: str, timeout_s: int) -> ExecResult:
        with self._warm_lock:
            for attempt in (1, 2):
                if self.warm_name is None:
                    self._start_warm()
                try:
                    p = subprocess.run(self.warm_exec_command(cmd), capture_output=True, text=True,
                                       errors="replace", timeout=timeout_s, check=False)
                except subprocess.TimeoutExpired as e:
                    # Процессы внутри не умирают вместе с docker exec: контейнер убирается целиком,
                    # следующая команда получит новый — как при холодном запуске.
                    self.close()
                    return ExecResult(-9, _txt(e.stdout), _txt(e.stderr), timed_out=True)
                if p.returncode and _container_gone(p.stderr) and attempt == 1:
                    # Контейнер исчез до запуска команды (OOM, перезапуск Docker): команда не выполнялась.
                    self.warm_name = None
                    continue
                if p.returncode == 137:
                    # Память кончилась у всего контейнера: дальше работать в нём нельзя.
                    self.close()
                return ExecResult(p.returncode, p.stdout, p.stderr)
        raise ToolError("Docker потерял контейнер задачи дважды подряд.")  # pragma: no cover

    def close(self) -> None:
        """Остановить контейнер задачи (по завершении, ошибке или тайм-ауту)."""
        name, self.warm_name = self.warm_name, None
        if name:
            _remove_container(name)


def image_for_stack(stack: str, python_image: str = "agentos-sandbox:py") -> str:
    """Выбрать образ по стеку спецификации без выполнения входного текста."""
    from ..core.stacks import for_text

    return for_text(stack).image_or(python_image)


def _remove_container(name: str) -> None:
    try:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=60, check=False)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass


def _container_gone(stderr: str) -> bool:
    return "No such container" in stderr or "is not running" in stderr


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def cleanup_stale_containers(run=subprocess.run, alive=_pid_alive) -> list[str]:
    """Убрать зависшие контейнеры Agent-OS.

    Тёплый контейнер удаляется, если процесс-владелец (pid в имени) уже не работает.
    Завершившиеся (exited, dead) контейнеры agentos-* удаляются всегда. Работающие холодные не трогаются:
    их владельца по имени не узнать.
    """
    try:
        listing = run(["docker", "ps", "-a", "--filter", "name=^agentos-",
                       "--format", "{{.Names}}\t{{.State}}"],
                      capture_output=True, text=True, timeout=30, check=False)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []
    if listing.returncode:
        return []
    removed = []
    for line in listing.stdout.splitlines():
        name, _, state = line.partition("\t")
        if not name.startswith("agentos-"):
            continue
        # "created" не трогаем: так выглядит контейнер, который соседний процесс как раз запускает.
        stale = state.strip() in {"exited", "dead"}
        if name.startswith(WARM_PREFIX):
            owner = name[len(WARM_PREFIX):].split("-", 1)[0]
            stale = stale or (owner.isdigit() and not alive(int(owner)))
        if stale:
            run(["docker", "rm", "-f", name], capture_output=True, timeout=60, check=False)
            removed.append(name)
    return removed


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
