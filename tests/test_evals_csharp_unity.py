"""T18.8: наборы evals/csharp и evals/unity — структура и --dry-run без модели и Docker."""

from pathlib import Path

import pytest

from agentos import cli
from agentos.agent.evals import _file_digest, dry_run, load_eval_task
from agentos.core.config import Config
from agentos.core.unity_rules import check_project
from agentos.tools import Workspace

ROOT = Path(__file__).parents[1] / "evals"


def tasks(suite: str):
    return [load_eval_task(path) for path in sorted((ROOT / suite).iterdir()) if path.is_dir()]


@pytest.mark.parametrize("suite, stack", [("csharp", "csharp"), ("unity", "unity")])
def test_suites_have_ten_valid_tasks(suite, stack):
    loaded = tasks(suite)
    assert len(loaded) == 10
    assert {task.meta.stack for task in loaded} == {stack}
    for task in loaded:
        assert task.meta.verify == "auto"
        assert any((task.root / "reference").rglob("*.cs")), task.id
        assert any((task.root / "hidden_tests").rglob("*.cs")), task.id
        assert not list(task.root.rglob("*.meta")), task.id


def test_csharp_hidden_tests_are_separate_xunit_project():
    for task in tasks("csharp"):
        project = (task.root / "hidden_tests" / "Hidden.Tests.csproj").read_text(encoding="utf-8")
        assert '<ProjectReference Include="../Kata/Kata.csproj" />' in project
        assert task.meta.hidden_verify == "agentos-dotnet test /work hidden_tests/Hidden.Tests.csproj"
        assert (task.root / "setup" / "Kata.sln").is_file()


def test_unity_references_follow_unity_rules_and_hidden_checks_compile_with_assets():
    for task in tasks("unity"):
        assert task.meta.hidden_dir == "Assets/AgentOSChecks"
        assert not {"Editor", "Tests"} & set(task.meta.hidden_dir.split("/"))
        assert task.meta.hidden_verify == "agentos-unity-check"
        assert check_project(task.root / "reference") == [], task.id
        assert "поведение в игре не проверяется" in task.prompt


def test_hidden_dir_excluded_from_change_digest(tmp_path):
    ws = Workspace(tmp_path)
    (tmp_path / "Assets" / "AgentOSChecks").mkdir(parents=True)
    (tmp_path / "Assets" / "AgentOSChecks" / "X.cs").write_text("x", encoding="utf-8")
    (tmp_path / "Assets" / "Game.cs").write_text("y", encoding="utf-8")
    assert list(_file_digest(ws, "Assets/AgentOSChecks")) == ["Assets/Game.cs"]


@pytest.mark.parametrize("suite", ["csharp", "unity"])
def test_dry_run_cli_needs_no_model_or_docker(suite, monkeypatch, capsys):
    cfg = Config.model_validate({"roles": {"fast": {"model": "x"}}, "root": str(ROOT.parent)})
    cfg.root = ROOT.parent
    monkeypatch.setattr(cli, "load_config", lambda path=None: cfg)
    monkeypatch.setattr(cli, "Router", lambda config: type("R", (), {"cfg": config})())
    monkeypatch.setattr("agentos.tools.sandbox.subprocess.run",
                        lambda *a, **k: pytest.fail("--dry-run не должен запускать процессы"))
    assert cli.main(["eval", "--suite", suite, "--dry-run"]) == 0
    output = capsys.readouterr().out
    assert output.count("стек=" + suite) == 10 and "Задач: 10" in output
    assert "agentos-sandbox:dotnet" in output


def test_dry_run_lines_describe_hidden_target():
    lines = dry_run(tasks("unity")[:1], "agentos-sandbox:py")
    assert "→ Assets/AgentOSChecks/" in lines[0] and "скрытая='agentos-unity-check'" in lines[0]
