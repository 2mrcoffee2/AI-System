import json
import subprocess

import pytest

from agentos.agent.forge.forge import (
    load_generated_tool,
    run_generated_tool,
    tool_digest,
)
from agentos.core.config import SandboxCfg
from agentos.tools import ToolError, Workspace
from agentos.tools import sandbox as sandbox_mod


def make_tool(tmp_path, manifest, verified=True):
    root = tmp_path / "sample_tool"
    (root / "tests").mkdir(parents=True)
    (root / "main.py").write_text("print('{}')")
    # T19.12: запускается только проверенный код — отпечаток main.py и тестов в манифесте.
    stamp = f"verified_sha256: {tool_digest(root)}\nverified_version: 0.1.0\n" if verified else ""
    (root / "manifest.yaml").write_text(manifest + stamp, encoding="utf-8")
    return root


def test_valid_generated_tool_manifest(tmp_path):
    root = make_tool(tmp_path, """name: sample_tool
version: 0.1.0
description: Пример инструмента
input_schema: {type: object}
output_schema: {type: object}
rights: {network: false, files: [data.txt]}
status: experimental
""")
    assert load_generated_tool(root).name == "sample_tool"


@pytest.mark.parametrize("field", [
    "output_schema: {}",
    "rights: {unknown: true}",
    "rights: {network: true}",
    "rights: {files: [../secret]}",
])
def test_invalid_generated_tool_manifest(tmp_path, field):
    base = """name: sample_tool
version: 0.1.0
description: Пример инструмента
input_schema: {type: object}
output_schema: {type: object}
"""
    with pytest.raises(ValueError):
        load_generated_tool(make_tool(tmp_path, base + field + "\n"))


def test_generated_tool_receives_only_allowed_files_and_no_network(tmp_path, monkeypatch):
    root = make_tool(tmp_path, """name: sample_tool
version: 0.1.0
description: Пример инструмента
input_schema: {type: object, required: [query]}
output_schema: {type: object}
rights: {network: false, files: [allowed.txt]}
""")
    ws = Workspace(tmp_path / "workspace")
    (ws.root / "allowed.txt").write_text("public")
    (ws.root / "private.txt").write_text("private")
    seen = []

    def fake_run(command, **kwargs):
        seen.append((command, kwargs))
        staged = next(part.removesuffix(":/work:ro") for part in command if part.endswith(":/work:ro"))
        from pathlib import Path
        assert (Path(staged) / "allowed.txt").read_text() == "public"
        assert not (Path(staged) / "private.txt").exists()
        return subprocess.CompletedProcess(command, 0, json.dumps({"ok": True}), "")

    monkeypatch.setattr(sandbox_mod.subprocess, "run", fake_run)
    result = run_generated_tool(root, ws, SandboxCfg(), {"query": "test"})
    assert result == {"ok": True}
    command, kwargs = seen[0]
    assert "--network" in command and command[command.index("--network") + 1] == "none"
    assert not any(str(ws.root) in part for part in command)
    assert kwargs["input"] == '{"query": "test"}'


def test_dynamic_file_right_rejects_escape(tmp_path):
    root = make_tool(tmp_path, """name: sample_tool
version: 0.1.0
description: Пример инструмента
input_schema: {type: object, required: [path]}
output_schema: {type: object}
rights: {network: false, files: [$path]}
""")
    ws = Workspace(tmp_path / "workspace")
    with pytest.raises(ToolError, match="за пределы"):
        run_generated_tool(root, ws, SandboxCfg(), {"path": "../secret"})
