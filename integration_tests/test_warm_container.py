"""T19.4 вживую: тёплый контейнер ведёт себя как холодный и убирается за собой."""

import subprocess

import pytest

from agentos.core.perf import SERIES_COMMANDS
from agentos.tools import DockerExecutor, Workspace

pytestmark = pytest.mark.docker


def names(prefix):
    out = subprocess.run(["docker", "ps", "-a", "--filter", f"name={prefix}", "--format", "{{.Names}}"],
                         capture_output=True, text=True, check=True).stdout
    return set(out.split())


def test_warm_series_same_output_as_cold(tmp_path):
    ws = Workspace(tmp_path / "work")
    cold = DockerExecutor(ws, "agentos-sandbox:py", read_only_workspace=True)
    warm = DockerExecutor(ws, "agentos-sandbox:py", read_only_workspace=True, warm=True)
    try:
        for command in SERIES_COMMANDS:
            a, b = cold.run(command, 60), warm.run(command, 60)
            assert (a.exit_code, a.stdout) == (b.exit_code, b.stdout), command
    finally:
        warm.close()


def test_warm_state_does_not_leak_between_commands(tmp_path):
    ws = Workspace(tmp_path / "work")
    ex = DockerExecutor(ws, "agentos-sandbox:py", warm=True)
    try:
        assert ex.run("echo secret > /tmp/left && (sleep 300 &) && echo started", 30).exit_code == 0
        probe = ex.run("ls -A /tmp; ps -eo pid,comm 2>/dev/null || ls /proc | grep -c '^[0-9]'", 30)
        assert "left" not in probe.stdout and "sleep 300" not in probe.stdout
        procs = ex.run("ls -d /proc/[0-9]* | wc -l", 30)
        assert int(procs.stdout.strip()) <= 6  # PID 1, его sleep, обёртка, bash, ls, wc
        network = ex.run("python -c 'import socket; socket.create_connection((\"1.1.1.1\", 53), 1)'", 20)
        assert network.exit_code != 0
        assert ex.run("touch /var/tmp/blocked", 10).exit_code != 0
        name = ex.warm_name
    finally:
        ex.close()
    assert name not in names(name)


def test_warm_timeout_removes_container(tmp_path):
    ex = DockerExecutor(Workspace(tmp_path / "work"), "agentos-sandbox:py", warm=True)
    assert ex.run("true", 30).exit_code == 0
    name = ex.warm_name
    assert ex.run("sleep 60", 2).timed_out
    assert name not in names(name) and ex.warm_name is None
    assert ex.run("echo again", 30).stdout.strip() == "again"
    ex.close()
