"""Живой контракт Docker-песочницы в отдельной CI job."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from agentos.tools import DockerExecutor, Workspace
from agentos.tools.base import ToolError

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


def test_panel_sandbox_mount_is_read_only_and_checks_still_run(tmp_path):
    ws = Workspace(tmp_path / "direct")
    with ws.open_file("test_probe.py", "w") as stream:
        stream.write("def test_probe():\n    assert True\n")
    executor = DockerExecutor(ws, "agentos-sandbox:py", read_only_workspace=True)
    assert executor.run("python -m pytest -q && ruff check .", 20).exit_code == 0
    assert executor.run("touch .env", 20).exit_code != 0
    assert executor.run("mkdir .git", 20).exit_code != 0
    assert not (ws.root / ".env").exists()
    assert not (ws.root / ".git").exists()
    (ws.root / ".git").mkdir()
    with pytest.raises(ToolError, match="mirror"):
        executor.run("test ! -e .git", 20)


@pytest.mark.parametrize("name,payload", [
    ("archive_reader", {"path": "missing.zip"}),
    ("csv_reader", {"path": "missing.csv"}),
    ("docx_reader", {"path": "missing.docx"}),
    ("pdf_reader", {"path": "missing.pdf"}),
    ("tree_search", {"path": ".", "pattern": "("}),
    ("xlsx_reader", {"path": "missing.xlsx"}),
])
def test_generated_reader_returns_structured_error(tmp_path, name, payload):
    ws = Workspace(tmp_path / "work")
    root = Path(__file__).resolve().parent.parent / "tools" / "generated" / name
    result = DockerExecutor(ws, "agentos-sandbox:py").run_tool_json(
        root, json.dumps(payload), timeout_s=20)
    assert result.exit_code == 0, result.stderr
    assert "error" in json.loads(result.stdout)
