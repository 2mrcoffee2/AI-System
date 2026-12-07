import subprocess

import pytest

from agentos.agent.forge import tool_lifecycle as lifecycle_module
from agentos.agent.forge.forge import tool_digest
from agentos.agent.forge.generated_registry import GeneratedRegistry
from agentos.agent.forge.tool_lifecycle import ToolLifecycle
from agentos.core.state import Store
from agentos.tools import ToolError


def test_promotion_requires_uses_and_human_confirmation(tmp_path, monkeypatch):
    class Fake:
        def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    root = tmp_path / "tools" / "generated"
    directory = root / "sample"
    (directory / "tests").mkdir(parents=True)
    (directory / "main.py").write_text("print('{}')")
    (directory / "manifest.yaml").write_text(
        "name: sample\nversion: 0.1.0\ndescription: пример инструмента\n"
        "input_schema: {type: object}\noutput_schema: {type: object}\n"
        f"verified_sha256: {tool_digest(directory)}\nverified_version: 0.1.0\n", encoding="utf-8")
    store = Store(tmp_path / "state.sqlite")
    registry = GeneratedRegistry(root, tmp_path / "index.sqlite", Fake())
    registry.load_all()
    lifecycle = ToolLifecycle(registry, store, tmp_path)
    monkeypatch.setattr(lifecycle, "_commit", lambda name, action: None)
    with pytest.raises(ToolError, match="успешных"):
        lifecycle.promote("sample", lambda text: True)
    for _ in range(3):
        lifecycle.record_use("sample", True)
    with pytest.raises(ToolError, match="подтверждено"):
        lifecycle.promote("sample", lambda text: False)
    assert registry.manifests["sample"].status == "experimental"
    lifecycle.promote("sample", lambda text: True)
    assert registry.manifests["sample"].status == "trusted"
    lifecycle.revoke("sample")
    assert "sample" not in registry.manifests


def test_git_version_commands_disable_hooks(tmp_path, monkeypatch):
    class Fake:
        def embed(self, texts):
            return [[1.0] for _ in texts]

    registry = GeneratedRegistry(tmp_path / "tools" / "generated", tmp_path / "index.sqlite", Fake())
    lifecycle = ToolLifecycle(registry, Store(tmp_path / "state.sqlite"), tmp_path)
    seen = []

    def fake_run(command, **kwargs):
        seen.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(lifecycle_module.subprocess, "run", fake_run)
    lifecycle._git("status")
    assert "core.hooksPath=/dev/null" in seen[0]
    assert "core.fsmonitor=false" in seen[0]
