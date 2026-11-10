"""Живой контракт Docker-песочницы в отдельной CI job."""

import os
import subprocess

import pytest

from agentos.tools import DockerExecutor, Workspace

pytestmark = pytest.mark.docker


def test_python_sandbox_runtime_contract(tmp_path):
    ws = Workspace(tmp_path / "work")
    executor = DockerExecutor(ws, "agentos-sandbox:py")
    result = executor.run("id -u; id -g; echo ok > probe.txt; touch /var/tmp/blocked", 20)
    assert result.exit_code != 0
    assert result.stdout.splitlines()[:2] == [str(os.getuid()), str(os.getgid())]
    assert "Read-only file system" in result.stderr
    assert (ws.root / "probe.txt").read_text(encoding="utf-8").strip() == "ok"
    (ws.root / "probe.txt").unlink()

    network = executor.run("python -c 'import socket; socket.create_connection((\"1.1.1.1\", 53), 1)'", 20)
    assert network.exit_code != 0
    timed = executor.run("sleep 30", 1)
    assert timed.timed_out
    remaining = subprocess.run(["docker", "ps", "--filter", "name=agentos-", "--format", "{{.Names}}"],
                               capture_output=True, text=True, check=True)
    assert not remaining.stdout.strip()
