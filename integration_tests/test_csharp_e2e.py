"""T18.3: сквозная задача C# с подставной моделью и настоящим образом agentos-sandbox:dotnet."""

import subprocess

import pytest

from agentos.agent.engine import TaskService
from agentos.core import dotnet
from agentos.core.config import Config
from agentos.core.router import ChatResult

pytestmark = pytest.mark.docker


@pytest.fixture(scope="module", autouse=True)
def image_built():
    if subprocess.run(["docker", "image", "inspect", "agentos-sandbox:dotnet"],
                      capture_output=True, check=False).returncode:
        pytest.fail("Образ agentos-sandbox:dotnet не собран: agentos sandbox build --all")


class Model:
    """Пишет файлы библиотеки и тестов одним ходом, затем finish; Critic всегда «pass»."""

    def __init__(self, files):
        self.cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}, "heavy": {"model": "fake"}},
                                          "sandbox": {"mode": "docker"}})
        self.files, self.calls = files, 0

    def role(self, _name):
        return self.cfg.roles["coder"]

    def chat(self, role, messages, tools=None, schema=None, **_kwargs):
        if schema is not None:
            return ChatResult(role, "fake", "{}", parsed=schema.model_validate({"pass": True, "issues": []}))
        self.calls += 1
        message = {"role": "assistant", "content": ""}
        if self.calls == 2:
            message["tool_calls"] = [{"function": {"name": "write_file", "arguments": {"path": path, "content": text}}}
                                     for path, text in self.files.items()]
        elif self.calls > 2:
            message["tool_calls"] = [{"function": {"name": "finish", "arguments": {"success": True, "summary": "ok"}}}]
        return ChatResult(role, "fake", "", raw={"message": message})


def test_model_written_library_passes_real_dotnet_check(tmp_path):
    files = dotnet.csharp_template("Calc")
    files["Calc/Fizz.cs"] = ("namespace Calc;\n\n/// <summary>FizzBuzz.</summary>\npublic static class Fizz\n{\n"
                             "    /// <summary>Слово для числа.</summary>\n    public static string Say(int value) =>\n"
                             "        value % 15 == 0 ? \"FizzBuzz\" : value % 3 == 0 ? \"Fizz\" : value % 5 == 0 ? \"Buzz\""
                             " : value.ToString(System.Globalization.CultureInfo.InvariantCulture);\n}\n")
    files["Calc.Tests/FizzTests.cs"] = ("using Calc;\nusing Xunit;\n\nnamespace Calc.Tests;\n\npublic class FizzTests\n{\n"
                                        "    [Theory]\n    [InlineData(3, \"Fizz\")]\n    [InlineData(10, \"Buzz\")]\n"
                                        "    [InlineData(30, \"FizzBuzz\")]\n    [InlineData(7, \"7\")]\n"
                                        "    public void SaysWords(int value, string expected)\n    {\n"
                                        "        Assert.Equal(expected, Fizz.Say(value));\n    }\n}\n")
    service = TaskService(Model(files), tmp_path / "data")
    task = service.run("FizzBuzz на C# с тестами", stack="csharp", use_memory=False, max_steps=6,
                       read_only_workspace=True)
    assert service.store.task(task)["status"] == "done"
    with service.store.connection() as db:
        rows = [row["result"] for row in db.execute(
            "SELECT result FROM actions WHERE json_extract(payload,'$.stage')='verify'")]
    assert "Passed!" in rows[-1] and "Passed:     5" in rows[-1]
    work = tmp_path / "data" / "projects" / task
    assert not (work / "Calc" / "obj").exists() and not (work / "Calc" / "bin").exists()


def test_failing_test_is_reported_and_task_not_done(tmp_path):
    files = dotnet.csharp_template("Calc")
    files["Calc.Tests/GreetingTests.cs"] = files["Calc.Tests/GreetingTests.cs"].replace("Привет, Мир!", "Пока")
    service = TaskService(Model(files), tmp_path / "data")
    task = service.run("Сломанный тест", stack="csharp", use_memory=False, max_steps=5, max_verify_attempts=1,
                       read_only_workspace=True)
    assert service.store.task(task)["status"] == "verify_failed"
