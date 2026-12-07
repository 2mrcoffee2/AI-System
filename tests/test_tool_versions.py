"""T19.12: жизненный цикл Tool-Forge — версии, проверка перед включением, пределы, доступ, отзыв."""

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

from agentos.agent.engine import TaskService
from agentos.agent.forge.forge import (
    ToolManifest,
    load_generated_tool,
    run_generated_tool,
    tool_digest,
)
from agentos.agent.forge.generated_registry import GeneratedRegistry
from agentos.agent.forge.tool_forge import ToolForge, write_manifest
from agentos.agent.forge.tool_lifecycle import ToolLifecycle
from agentos.core import task_stats
from agentos.core.config import Config, SandboxCfg
from agentos.core.router import ChatResult
from agentos.core.state import Store
from agentos.tools import ToolError, Workspace
from agentos.tools import sandbox as sandbox_mod
from agentos.tools.sandbox import ExecResult

MANIFEST = {"name": "word_count", "version": "1.0.0", "description": "Посчитать слова в текстовом файле проекта",
            "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
            "output_schema": {"type": "object"}, "rights": {"network": False, "files": ["$path"]}}
MAIN = "import json, sys\nprint(json.dumps({'words': 3}))\n"
TEST = ("import json, subprocess, sys\n\ndef test_tool():\n"
        "    out = subprocess.run([sys.executable, '/tool/main.py'], input='{}', capture_output=True, text=True)\n"
        "    assert json.loads(out.stdout)['words'] == 3\n")


def make(root, *, verified=True, main=MAIN, test=TEST, **changes):
    directory = root / "word_count"
    (directory / "tests").mkdir(parents=True, exist_ok=True)
    (directory / "main.py").write_text(main, encoding="utf-8")
    (directory / "tests" / "test_tool.py").write_text(test, encoding="utf-8")
    data = {**MANIFEST, **changes}
    if verified:
        data |= {"verified_sha256": tool_digest(directory), "verified_version": data["version"]}
    (directory / "manifest.yaml").write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return directory


def registry(tmp_path):
    return GeneratedRegistry(tmp_path / "tools" / "generated", tmp_path / "index.sqlite", None, use_memory=False)


class ToolTests:
    """Подставной Docker для тестов инструмента: результат по сценарию, команды запоминаются."""

    calls: list = []  # noqa: RUF012 — общий журнал подставного Docker на время теста

    def __init__(self, ws, image, memory, cpus, allow_network):
        assert not allow_network
        self.ok = getattr(ToolTests, "ok", True)

    def run_tool_tests(self, directory, timeout):
        ToolTests.calls.append(directory)
        return ExecResult(0 if self.ok else 1, "1 passed" if self.ok else "1 failed", "")


@pytest.mark.parametrize(("field", "value"), [("version", "1.0"), ("version", "v1.0.0"), ("description", "мало"),
                                              ("description", "x" * 501), ("limits", {"timeout_s": 0}),
                                              ("limits", {"timeout_s": 1801}), ("limits", {"max_output_kb": 5000}),
                                              ("limits", {"network": True})])
def test_manifest_version_description_and_limits_validated(field, value):
    with pytest.raises(ValueError):
        ToolManifest.model_validate({**MANIFEST, field: value})
    assert ToolManifest.model_validate(MANIFEST).limits.timeout_s == 300


@pytest.mark.security
def test_only_verified_unchanged_code_is_enabled(tmp_path):
    reg = registry(tmp_path)
    make(reg.directory, verified=False)
    reg.load_all()
    assert "word_count" not in reg.manifests and "не проверен" in reg.unverified["word_count"]
    directory = make(reg.directory)
    reg.load_all()
    assert "word_count" in reg.manifests and not reg.unverified
    (directory / "main.py").write_text(MAIN + "# правка без проверки\n", encoding="utf-8")
    reg.load_all()
    assert "word_count" not in reg.manifests and "изменён после проверки" in reg.unverified["word_count"]
    # Отпечаток подделан под опасный код — статический анализ всё равно не даёт включить.
    make(reg.directory, main="import socket\nprint('{}')\n")
    reg.load_all()
    assert "word_count" not in reg.manifests and "статический анализ" in reg.unverified["word_count"]
    (reg.directory / "broken").mkdir()
    (reg.directory / "broken" / "manifest.yaml").write_text("name: [", encoding="utf-8")
    reg.load_all()  # битый соседний инструмент не мешает
    assert "broken" in reg.unverified


def test_verify_runs_scan_and_tests_and_requires_version_bump(tmp_path):
    reg = registry(tmp_path)
    directory = make(reg.directory, verified=False)
    forge = ToolForge(reg, Workspace(tmp_path / "w"), SandboxCfg(), executor_factory=ToolTests)
    ToolTests.ok, ToolTests.calls = True, []
    verified = forge.verify("word_count")
    assert verified.verified_sha256 == tool_digest(directory) and ToolTests.calls == [directory]
    assert "word_count" in reg.manifests
    (directory / "main.py").write_text(MAIN.replace("3", "4"), encoding="utf-8")
    with pytest.raises(ToolError, match="повысьте version"):
        forge.verify("word_count")
    manifest = load_generated_tool(directory)
    write_manifest(directory, manifest.model_copy(update={"version": "1.1.0"}))
    ToolTests.ok = False
    with pytest.raises(ToolError, match="Тесты инструмента не прошли"):
        forge.verify("word_count")
    reg.load_all()
    assert "word_count" not in reg.manifests  # провал проверки не включает новую версию
    ToolTests.ok = True
    assert forge.verify("word_count").verified_version == "1.1.0"
    assert reg.manifests["word_count"].version == "1.1.0"


@pytest.mark.security
def test_scan_policy_main_strict_tests_allow_only_subprocess(tmp_path):
    reg = registry(tmp_path)
    forge = ToolForge(reg, Workspace(tmp_path / "w"), SandboxCfg(), executor_factory=ToolTests)
    ToolTests.ok = True
    make(reg.directory, verified=False, main="import subprocess\nprint('{}')\n")
    with pytest.raises(ToolError, match="Запрещённый импорт"):
        forge.verify("word_count")
    make(reg.directory, verified=False, test="import socket\n\ndef test_x():\n    assert True\n")
    with pytest.raises(ToolError, match="Запрещённый импорт"):
        forge.verify("word_count")
    make(reg.directory, verified=False, test="import os\n\ndef test_x():\n    os.system('id')\n")
    with pytest.raises(ToolError):
        forge.verify("word_count")
    make(reg.directory, verified=False)
    forge.verify("word_count")  # subprocess в тестах допустим: тесты идут только в Docker


def fake_docker(monkeypatch, stdout='{"words": 3}', timed_out=False):
    seen = {}

    def run(command, **kwargs):
        if command[:2] == ["docker", "kill"]:
            return subprocess.CompletedProcess(command, 0, "", "")
        seen["command"], seen["timeout"] = command, kwargs.get("timeout")
        if timed_out:
            raise subprocess.TimeoutExpired(command, kwargs.get("timeout"))
        return subprocess.CompletedProcess(command, 0, stdout, "")

    monkeypatch.setattr(sandbox_mod.subprocess, "run", run)
    return seen


def test_run_respects_limits_and_verification(tmp_path, monkeypatch):
    ws = Workspace(tmp_path / "project")
    (ws.root / "a.txt").write_text("a b c", encoding="utf-8")
    directory = make(tmp_path / "gen", limits={"timeout_s": 7, "max_output_kb": 1})
    seen = fake_docker(monkeypatch)
    assert run_generated_tool(directory, ws, SandboxCfg(max_timeout_s=1800), {"path": "a.txt"}) == {"words": 3}
    assert seen["timeout"] == 7
    run_generated_tool(directory, ws, SandboxCfg(max_timeout_s=5), {"path": "a.txt"})
    assert seen["timeout"] == 5  # предел песочницы сильнее манифеста
    fake_docker(monkeypatch, stdout=json.dumps({"text": "x" * 2000}))
    with pytest.raises(ToolError, match="больше 1 КБ"):
        run_generated_tool(directory, ws, SandboxCfg(), {"path": "a.txt"})
    fake_docker(monkeypatch, timed_out=True)
    with pytest.raises(ToolError, match="не уложился в 7 с"):
        run_generated_tool(directory, ws, SandboxCfg(), {"path": "a.txt"})
    unverified = make(tmp_path / "raw", verified=False)
    with pytest.raises(ToolError, match="не проверен"):
        run_generated_tool(unverified, ws, SandboxCfg(), {"path": "a.txt"})


@pytest.mark.security
@pytest.mark.parametrize("path", ["../outside.txt", "/etc/passwd", "link.txt", ".env", "sub\\..\\..\\x"])
def test_tool_cannot_read_outside_project(tmp_path, monkeypatch, path):
    ws = Workspace(tmp_path / "project")
    (tmp_path / "outside.txt").write_text("секрет", encoding="utf-8")
    os.symlink(tmp_path / "outside.txt", ws.root / "link.txt")
    (ws.root / ".env").write_text("KEY=1\n", encoding="utf-8")
    directory = make(tmp_path / "gen")
    seen = fake_docker(monkeypatch)
    with pytest.raises(ToolError):
        run_generated_tool(directory, ws, SandboxCfg(), {"path": path})
    assert "command" not in seen  # до Docker дело не дошло


def test_revoke_keeps_finished_task_intact(tmp_path, monkeypatch):
    from agentos.agent.critic import Verdict

    monkeypatch.setattr("agentos.agent.critic.review_step", lambda *a, **k: Verdict.model_validate({"pass": True}))
    generated = tmp_path / "tools" / "generated"
    make(generated)
    monkeypatch.setattr("agentos.agent.engine.run_generated_tool", lambda *a, **k: {"words": 3})
    turns = [[], [("find_tool", {"query": "посчитать слова"})], [("word_count", {"path": "a.txt"})],
             [("write_file", {"path": "result.txt", "content": "3\n"}), ("finish", {"success": True, "summary": "ok"})]]

    class Model:
        cfg = Config.model_validate({"roles": {"coder": {"model": "m"}}})

        def role(self, _name):
            return self.cfg.roles["coder"]

        def chat(self, role, messages, tools=None, **kwargs):
            calls = turns.pop(0) if turns else [("finish", {"success": True, "summary": "ok"})]
            return ChatResult(role, "m", "", raw={"message": {"role": "assistant", "content": "", "tool_calls": [
                {"function": {"name": n, "arguments": a}} for n, a in calls]}})

    model = Model()
    model.cfg.root = tmp_path

    class Passing:
        def __init__(self, ws):
            self.ws = ws

        def run(self, cmd, timeout_s):
            return ExecResult(0, "ok", "")

    service = TaskService(model, tmp_path / "data")
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "a.txt").write_text("a b c", encoding="utf-8")
    # Сгенерированный инструмент всегда требует подтверждения человека — здесь его даёт тест.
    task = service.run("Посчитай слова", executor_factory=Passing, workspace=tmp_path / "p", use_memory=False,
                       verify="true", max_steps=8, confirm=lambda name, args: True)
    assert service.store.task(task)["status"] == "done"
    used = [json.loads(e["payload"]) for e in service.store.events(task) if e["component"] == "generated_tool"]
    assert used and used[0]["name"] == "word_count" and used[0]["version"] == "1.0.0" and used[0]["sha256"]

    reg = GeneratedRegistry(generated, tmp_path / "index.sqlite", None, use_memory=False)
    reg.load_all()
    lifecycle = ToolLifecycle(reg, Store(tmp_path / "data" / "state.sqlite"), tmp_path)
    monkeypatch.setattr(lifecycle, "_commit", lambda name, action: None)
    lifecycle.revoke("word_count")
    assert "word_count" not in reg.manifests and (generated / "word_count" / "main.py").is_file()
    # Завершённая задача, её журнал и статистика не зависят от того, включён ли инструмент.
    assert service.store.task(task)["status"] == "done"
    assert [e["component"] for e in service.store.events(task)].count("generated_tool") == 1
    assert task_stats.task_metrics(service.store, task)["outcome"] == "done"
    monkeypatch.undo()
    with pytest.raises(ToolError, match="отозван"):
        run_generated_tool(generated / "word_count", Workspace(tmp_path / "p"), SandboxCfg(), {"path": "a.txt"})
    reg.load_all()
    assert "word_count" not in reg.manifests and "word_count" not in reg.unverified


def test_repository_tools_are_verified():
    root = Path(__file__).parents[1] / "tools" / "generated"
    reg = GeneratedRegistry(root, Path("/nonexistent/index.sqlite"), None, use_memory=False)
    reg.load_all()
    assert not reg.unverified, reg.unverified
    assert len(reg.manifests) == 6
