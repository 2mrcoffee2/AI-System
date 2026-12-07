"""T19.4: тёплый контейнер задачи — флаги как у холодного запуска, жизненный цикл, очистка, кэш."""

import subprocess
from types import SimpleNamespace

import pytest

from agentos.agent.dependencies import DependencyArgs, DependencyBroker, cached_wheel
from agentos.agent.engine import TaskService
from agentos.core.config import Config
from agentos.tools import DockerExecutor, Workspace, build_executor
from agentos.tools import sandbox as sandbox_module
from agentos.tools.base import ToolError
from agentos.tools.sandbox import WARM_KEEPER, WARM_PREFIX, cleanup_stale_containers


def completed(command, code=0, out="", err=""):
    return subprocess.CompletedProcess(command, code, out, err)


class FakeDocker:
    """Подставной docker: запоминает команды, отвечает по сценарию."""

    def __init__(self, exec_results=None):
        self.calls = []
        self.exec_results = list(exec_results or [])

    def __call__(self, command, **kwargs):
        self.calls.append(command)
        if command[:2] == ["docker", "exec"]:
            result = self.exec_results.pop(0) if self.exec_results else (0, "ok", "")
            if result == "timeout":
                raise subprocess.TimeoutExpired(command, kwargs.get("timeout"))
            return completed(command, *result)
        return completed(command, 0, "container-id\n", "")

    def of(self, verb):
        return [call for call in self.calls if call[:2] == ["docker", verb]]


@pytest.fixture
def docker(monkeypatch):
    fake = FakeDocker()
    monkeypatch.setattr(sandbox_module.subprocess, "run", fake)
    return fake


def executor(tmp_path, **kwargs):
    return DockerExecutor(Workspace(tmp_path / "work"), "agentos-sandbox:py", **kwargs)


def strip_variable(command):
    """Убрать имя контейнера и исполняемую часть: остаются флаги и образ."""
    args = list(command)
    name_at = args.index("--name")
    del args[name_at:name_at + 2]
    image_at = args.index("agentos-sandbox:py")
    return args[:image_at + 1]


@pytest.mark.security
@pytest.mark.parametrize("options", [{}, {"read_only_workspace": True}, {"allow_network": False, "memory": "1g"}])
def test_warm_container_flags_identical_to_cold_run(tmp_path, options):
    ex = executor(tmp_path, warm=True, **options)
    cold = ex.build_command("pytest -q", "agentos-cold")
    warm = ex.warm_start_command(WARM_PREFIX + "1-abc")
    assert warm[:3] == ["docker", "run", "-d"]
    assert strip_variable([warm[0], warm[1], *warm[3:]]) == strip_variable(cold)
    for flag in ("--network", "none", "--cap-drop", "ALL", "no-new-privileges", "--read-only", "--pids-limit",
                 "--rm", "--pull=never"):
        assert flag in warm
    assert warm[-len(WARM_KEEPER):] == WARM_KEEPER


@pytest.mark.security
def test_exec_runs_command_as_argument_not_interpolated(tmp_path, docker):
    ex = executor(tmp_path, warm=True)
    ex.run("echo $HOME; rm -rf / --no-preserve-root'\"", 30)
    exec_call = docker.of("exec")[0]
    # Команда модели — отдельный аргумент обёртки ($1), а не часть текста скрипта.
    assert exec_call[-1] == "echo $HOME; rm -rf / --no-preserve-root'\""
    assert exec_call[:4] == ["docker", "exec", "-w", "/work"]
    assert "--privileged" not in exec_call and "-u" not in exec_call and "--user" not in exec_call
    assert "kill -9" in exec_call[-3] and "rm -rf /tmp/*" in exec_call[-3]


@pytest.mark.security
def test_secrets_checked_before_each_warm_command(tmp_path, docker):
    ex = executor(tmp_path, warm=True)
    (ex.ws.root / ".env").write_text("KEY=1\n", encoding="utf-8")
    with pytest.raises(ToolError):
        ex.run("true", 10)
    assert docker.calls == []


def test_one_container_per_task_and_close(tmp_path, docker):
    ex = executor(tmp_path, warm=True)
    for _ in range(10):
        assert ex.run("true", 10).exit_code == 0
    assert len(docker.of("run")) == 1 and len(docker.of("exec")) == 10
    name = ex.warm_name
    assert name.startswith(WARM_PREFIX)
    ex.close()
    assert docker.of("rm")[-1] == ["docker", "rm", "-f", name] and ex.warm_name is None
    ex.close()  # повторно — без вызовов
    assert len(docker.of("rm")) == 1


def test_cold_mode_unchanged(tmp_path, docker):
    ex = executor(tmp_path)
    ex.run("true", 10)
    ex.run("true", 10)
    assert len(docker.of("run")) == 2 and not docker.of("exec") and "-d" not in docker.of("run")[0]


def test_timeout_kills_whole_container_and_next_command_gets_new_one(tmp_path, docker):
    docker.exec_results = ["timeout", (0, "ok", "")]
    ex = executor(tmp_path, warm=True)
    result = ex.run("sleep 999", 1)
    first = docker.of("run")[0][docker.of("run")[0].index("--name") + 1]
    assert result.timed_out and ["docker", "rm", "-f", first] in docker.calls and ex.warm_name is None
    assert ex.run("true", 10).exit_code == 0
    assert len(docker.of("run")) == 2 and ex.warm_name != first


def test_lost_container_restarted_once_and_oom_closes(tmp_path, docker):
    docker.exec_results = [(1, "", "Error response from daemon: container x is not running"), (0, "ok", ""),
                           (137, "", "Killed")]
    ex = executor(tmp_path, warm=True)
    assert ex.run("true", 10).stdout == "ok"
    assert len(docker.of("run")) == 2
    assert ex.run("python big.py", 10).exit_code == 137 and ex.warm_name is None


def test_start_failure_reports_missing_image(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox_module.subprocess, "run",
                        lambda command, **kwargs: completed(command, 125, "", "Unable to find image"))
    with pytest.raises(ToolError, match="agentos sandbox build"):
        executor(tmp_path, warm=True).run("true", 10)


def test_build_executor_warm_only_on_request_and_by_config(tmp_path):
    ws = Workspace(tmp_path / "w")
    on = Config.model_validate({"roles": {"coder": {"model": "m"}}})
    off = Config.model_validate({"roles": {"coder": {"model": "m"}}, "sandbox": {"warm": False}})
    assert build_executor(on, ws, warm=True).warm and not build_executor(on, ws).warm
    assert not build_executor(off, ws, warm=True).warm


class ClosingExecutor:
    def __init__(self, ws):
        self.ws, self.closed = ws, 0

    def run(self, cmd, timeout_s):
        raise RuntimeError("сбой команды")

    def close(self):
        self.closed += 1


def test_engine_closes_container_on_success_and_on_crash(tmp_path):
    from agentos.core.router import ChatResult

    made = []

    def factory(ws):
        made.append(ClosingExecutor(ws))
        return made[-1]

    class Model:
        cfg = Config.model_validate({"roles": {"coder": {"model": "m"}}})

        def role(self, _name):
            return self.cfg.roles["coder"]

        def chat(self, role, messages, tools=None, schema=None, **kwargs):
            call = {"name": "run_command", "arguments": {"cmd": "boom"}}
            return ChatResult(role, "m", "", raw={"message": {"role": "assistant", "content": "",
                                                              "tool_calls": [{"function": call}]}})

    service = TaskService(Model(), tmp_path / "data")
    service.run("x", executor_factory=factory, workspace=tmp_path / "p", use_memory=False, max_steps=2)
    assert made and made[-1].closed == 1


def test_cleanup_removes_only_stale_containers():
    listing = "\n".join([
        f"{WARM_PREFIX}111-aaaa\trunning",     # владелец жив — оставить
        f"{WARM_PREFIX}222-bbbb\trunning",     # владелец умер — удалить
        "agentos-1234abcd\trunning",          # холодный работающий — не трогать
        "agentos-dependency-1\texited",       # завершившийся — удалить
        "agentos-tool-2\tcreated",            # запускается соседом — не трогать
    ])
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout=listing if command[1] == "ps" else "")

    removed = cleanup_stale_containers(run=run, alive=lambda pid: pid == 111)
    assert removed == [f"{WARM_PREFIX}222-bbbb", "agentos-dependency-1"]
    assert calls[0][:4] == ["docker", "ps", "-a", "--filter"]
    assert cleanup_stale_containers(run=lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError())) == []


def test_cli_sandbox_clean(monkeypatch, capsys):
    from agentos import cli

    monkeypatch.setattr("agentos.tools.sandbox.cleanup_stale_containers", lambda: ["agentos-warm-9-x"])
    router = SimpleNamespace(cfg=Config.model_validate({"roles": {"coder": {"model": "m"}}}))
    assert cli.cmd_sandbox(router, SimpleNamespace(action="clean", all=False)) == 0
    assert "agentos-warm-9-x" in capsys.readouterr().out


def test_cached_wheel_skips_download(tmp_path, monkeypatch):
    cache = tmp_path / "wheelhouse"
    (cache / "python").mkdir(parents=True)
    (cache / "python" / "typing_extensions-4.12.2-py3-none-any.whl").write_bytes(b"wheel")
    assert cached_wheel(cache / "python", "typing-extensions", "4.12.2")
    assert cached_wheel(cache / "python", "typing-extensions", "4.12.1") is None
    cfg = Config.model_validate({"roles": {"coder": {"model": "m"}},
                                 "dependencies": {"python": ["typing-extensions"]}})
    ws = Workspace(tmp_path / "work")
    commands = []
    broker = DependencyBroker(cfg, DockerExecutor(ws, "agentos-sandbox:py"), cache)
    monkeypatch.setattr(broker, "_run", lambda command, timeout=180: commands.append(command))
    broker.request(DependencyArgs(ecosystem="python", name="typing-extensions", version="4.12.2"))
    assert not any("download" in command for command in commands)
    assert any("--no-index" in command for command in commands)
    commands.clear()
    broker.request(DependencyArgs(ecosystem="python", name="typing-extensions", version="4.12.1"))
    assert "download" in commands[0]


def test_cached_wheel_falls_back_to_download_when_dependencies_missing(tmp_path, monkeypatch):
    cache = tmp_path / "wheelhouse"
    (cache / "python").mkdir(parents=True)
    (cache / "python" / "httpx-0.27.0-py3-none-any.whl").write_bytes(b"wheel")
    cfg = Config.model_validate({"roles": {"coder": {"model": "m"}}})
    broker = DependencyBroker(cfg, DockerExecutor(Workspace(tmp_path / "work"), "agentos-sandbox:py"), cache)
    commands = []

    def run(command, timeout=180):
        commands.append(command)
        if command[0] == "docker" and sum(c[0] == "docker" for c in commands) == 1:
            raise ToolError("нет anyio в кэше")

    monkeypatch.setattr(broker, "_run", run)
    broker.request(DependencyArgs(ecosystem="python", name="httpx", version="0.27.0"))
    assert [command[0] == "docker" for command in commands] == [True, False, True]
