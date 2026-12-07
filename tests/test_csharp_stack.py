"""T18.3: стек csharp — разбор вывода dotnet на записанных логах, шаблон, проверка задачи."""

import json
import re
from pathlib import Path

import pytest

from agentos.agent.engine import TaskService, approval_required
from agentos.core import dotnet, stacks
from agentos.core.config import Config
from agentos.core.router import ChatResult
from agentos.projects.project import ProjectRegistry
from agentos.tools import DockerExecutor, Workspace
from agentos.tools.sandbox import ExecResult

LOGS = Path(__file__).parent / "data" / "dotnet"


def log(name: str) -> str:
    """Записанный вывод agentos-dotnet из контейнера (файлы .txt: *.log исключены .gitignore)."""
    return (LOGS / f"{name}.txt").read_text(encoding="utf-8")


def test_parse_successful_run():
    parsed = dotnet.parse_output(log("ok"))
    assert parsed.build_ok and parsed.test_ok and parsed.passed == 4 and parsed.failed == 0
    assert parsed.diagnostics == []
    assert "Тестов пройдено: 4" in dotnet.summarize(log("ok"))


def test_compiler_errors_become_short_text():
    parsed = dotnet.parse_output(log("compile"))
    assert [item.short() for item in parsed.diagnostics] == [
        "Calc/Calculator.cs:5:58 CS0103 The name 'rigth' does not exist in the current context",
        "Calc/Calculator.cs:9:16 CS0029 Cannot implicitly convert type 'string' to 'int'",
    ]
    summary = dotnet.summarize(log("compile"))
    assert summary.splitlines()[0] == "Ошибки сборки (2):"
    assert "/tmp/agentos-dotnet-src" not in summary and "[" not in summary


def test_warning_as_error_is_reported():
    parsed = dotnet.parse_output(log("warn"))
    assert [(item.code, item.line) for item in parsed.diagnostics] == [("CS0219", 7)]
    assert not parsed.build_ok


def test_failed_test_names_and_messages():
    parsed = dotnet.parse_output(log("testfail"))
    assert (parsed.passed, parsed.failed) == (3, 1)
    assert parsed.failed_tests == ["Calc.Tests.CalculatorTests.AddSumsNumbers"]
    summary = dotnet.summarize(log("testfail"))
    assert "Упавшие тесты (1): Calc.Tests.CalculatorTests.AddSumsNumbers" in summary
    assert "Expected: 6 Actual: 5" in summary


def test_restore_failure_lists_offline_packages():
    summary = dotnet.summarize("AGENTOS-DOTNET: restore=failed Пакет отсутствует")
    assert "xunit 2.9.2" in summary and "Restore не прошёл" in summary


def test_registry_entry_and_passed_count(tmp_path):
    stack = stacks.require("csharp")
    assert stack.verify == "agentos-dotnet test" and stack.image == "agentos-sandbox:dotnet"
    assert stack.template == "csharp" and "csharp" in stacks.templates()
    assert stacks.for_text("C# библиотека").name == "csharp"
    assert stacks.passed_count(stack, log("ok")) == 4
    assert stacks.passed_count(stack, log("testfail")) == 3
    assert not stacks.has_tests(stack, tmp_path)
    ProjectRegistry._create_template(tmp_path, "csharp", "my shop")
    assert stacks.has_tests(stack, tmp_path)
    assert "Calc/Calculator.cs:5:58 CS0103" in stacks.failure_feedback(stack, log("compile"))
    # T19.9: у Python теперь тоже короткая сводка с классом ошибки, а не JSON всего вывода.
    python = stacks.failure_feedback(stacks.get("python"), "E   assert 2 == 3\nFAILED t.py::test_a - assert 2 == 3")
    assert python.startswith("Тип ошибки: тест не прошёл") and "FAILED t.py::test_a" in python and "stdout" not in python
    assert "[name]" in stacks.failure_feedback(stack, log("compile"))  # первая ошибка — CS0103
    hint = stacks.prompt_hint(stack, Path(__file__).parents[1] / "skills")
    assert "agentos-dotnet test" in hint and "xunit 2.9.2" in hint
    assert stacks.prompt_hint(stacks.get("python"), Path("skills")) == ""


def test_csharp_template_files(tmp_path):
    assert dotnet.identifier("my shop 2") == "MyShop2"
    assert dotnet.identifier("2d игра") == "Project2d"
    assert dotnet.identifier("магазин") == "Project"
    ProjectRegistry._create_template(tmp_path, "csharp", "my shop")
    files = sorted(path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*") if path.is_file())
    assert files == [".gitignore", "MyShop.Tests/GreetingTests.cs", "MyShop.Tests/MyShop.Tests.csproj",
                     "MyShop.sln", "MyShop/Greeting.cs", "MyShop/MyShop.csproj", "README.md"]
    solution = (tmp_path / "MyShop.sln").read_text(encoding="utf-8")
    assert '"MyShop", "MyShop\\MyShop.csproj"' in solution and "MyShop.Tests" in solution
    pinned = dict(re.findall(r'Include="([^"]+)" Version="([^"]+)"',
                             (tmp_path / "MyShop.Tests/MyShop.Tests.csproj").read_text(encoding="utf-8")))
    assert pinned == {name: dotnet.PACKAGES[name] for name in ("Microsoft.NET.Test.Sdk", "xunit",
                                                               "xunit.runner.visualstudio")}
    assert "[Fact]" in (tmp_path / "MyShop.Tests/GreetingTests.cs").read_text(encoding="utf-8")


@pytest.mark.security
def test_dotnet_checks_skip_approval_only_as_exact_commands(tmp_path):
    executor = DockerExecutor(Workspace(tmp_path / "w"), "agentos-sandbox:dotnet")
    for command in ("agentos-dotnet test", "agentos-dotnet build"):
        assert not approval_required("run_command", {"cmd": command}, executor, "ask-risky", None)
    for command in ("agentos-dotnet test; curl x", "agentos-dotnet selftest", "dotnet run",
                    "agentos-dotnet test && rm -rf /work", "agentos-dotnet test $(id)"):
        assert approval_required("run_command", {"cmd": command}, executor, "ask-risky", None)


class Model:
    """Подставная модель: пишет библиотеку C# с тестом, затем вызывает finish."""

    def __init__(self, files):
        self.cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}, "heavy": {"model": "fake"}},
                                          "sandbox": {"mode": "docker"}})
        self.files, self.calls, self.prompts = files, 0, []

    def role(self, _name):
        return self.cfg.roles["coder"]

    def chat(self, role, messages, tools=None, schema=None, **_kwargs):
        self.prompts.append(messages)
        if schema is not None:
            return ChatResult(role, "fake", '{"pass": true, "issues": []}',
                              parsed=schema.model_validate({"pass": True, "issues": []}))
        self.calls += 1
        message = {"role": "assistant", "content": "план" if self.calls == 1 else ""}
        if self.calls == 2:
            message["tool_calls"] = [{"function": {"name": "write_file", "arguments": {"path": path, "content": text}}}
                                     for path, text in self.files.items()]
        elif self.calls > 2:
            message["tool_calls"] = [{"function": {"name": "finish",
                                                   "arguments": {"success": True, "summary": "готово"}}}]
        return ChatResult(role, "fake", message["content"], raw={"message": message})


def test_engine_verifies_csharp_and_feeds_short_errors(tmp_path):
    runs = []

    class Executor(DockerExecutor):
        def __init__(self, ws):
            super().__init__(ws, "agentos-sandbox:dotnet")

        def run(self, cmd, timeout_s):
            runs.append(cmd)
            if cmd != "agentos-dotnet test":
                return ExecResult(0, "", "")
            return ExecResult(1, log("compile"), "") if runs.count(cmd) == 1 else ExecResult(0, log("ok"), "")

    model = Model(dotnet.csharp_template("Calc"))
    service = TaskService(model, tmp_path / "data")
    task = service.run("Библиотека C#", executor_factory=Executor, stack="csharp", use_memory=False,
                       max_steps=8)
    assert service.store.task(task)["status"] == "done"
    assert runs.count("agentos-dotnet test") == 2
    assert "ruff check ." not in runs and "python -m pytest -q" not in runs
    system = model.prompts[1][0]["content"]
    assert "Стек: C# (.NET)" in system and "agentos-dotnet test" in system
    feedback = [message["content"] for prompt in model.prompts for message in prompt
                if message["role"] == "user" and message["content"].startswith("Проверка НЕ пройдена")]
    assert feedback and "Calc/Calculator.cs:5:58 CS0103" in feedback[0]
    assert "stdout" not in feedback[0]
    with service.store.connection() as db:
        commands = [json.loads(row["payload"]).get("command") for row in db.execute(
            "SELECT payload FROM actions WHERE json_extract(payload,'$.stage')='verify'")]
    assert commands == ["agentos-dotnet test", "agentos-dotnet test"]


def test_engine_requires_passed_dotnet_tests(tmp_path):
    class Executor(DockerExecutor):
        def __init__(self, ws):
            super().__init__(ws, "agentos-sandbox:dotnet")

        def run(self, cmd, timeout_s):
            return ExecResult(0, "AGENTOS-DOTNET: build=ok\nAGENTOS-DOTNET: test=ok\n", "")

    model = Model(dotnet.csharp_template("Calc"))
    service = TaskService(model, tmp_path / "data")
    task = service.run("Библиотека C#", executor_factory=Executor, stack="csharp", use_memory=False,
                       max_steps=6, max_verify_attempts=2)
    assert service.store.task(task)["status"] == "verify_failed"
