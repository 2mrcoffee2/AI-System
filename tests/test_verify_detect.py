"""T19.0: проверка auto для node и build-tools вместо ошибочного pytest; README для react/express."""

import json

import pytest

from agentos.agent.delivery import ensure_delivery_files
from agentos.agent.engine import TaskService
from agentos.core import stacks
from agentos.core.config import Config
from agentos.core.router import ChatResult
from agentos.tools import DockerExecutor, Workspace
from agentos.tools.sandbox import ExecResult

NODE = stacks.get("node")
BUILD = stacks.get("build-tools")


def write(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_node_uses_npm_test_only_when_script_exists(tmp_path):
    assert stacks.verify_command(NODE, tmp_path) is None
    write(tmp_path, "package.json", json.dumps({"scripts": {"test": "echo \"Error: no test specified\" && exit 1"}}))
    assert stacks.verify_command(NODE, tmp_path) is None
    write(tmp_path, "package.json", json.dumps({"scripts": {"start": "node index.js"}}))
    assert stacks.verify_command(NODE, tmp_path) is None
    write(tmp_path, "package.json", "{broken")
    assert stacks.verify_command(NODE, tmp_path) is None
    write(tmp_path, "package.json", json.dumps({"scripts": {"test": "node --test"}}))
    assert stacks.verify_command(NODE, tmp_path) == "npm test --silent"


def test_build_tools_detect_cmake_make_cargo(tmp_path):
    assert stacks.verify_command(BUILD, tmp_path) is None
    write(tmp_path, "Makefile", "all:\n\tcc main.c\n")
    assert stacks.verify_command(BUILD, tmp_path).endswith("&& make")
    write(tmp_path, "Makefile", "all:\n\tcc main.c\ntest: all\n\t./a.out\n")
    command = stacks.verify_command(BUILD, tmp_path)
    assert command.startswith(stacks.BUILD_COPY) and command.endswith("make && make test")
    write(tmp_path, "CMakeLists.txt", "project(x)\n")
    assert "cmake --build /tmp/agentos-cmake" in stacks.verify_command(BUILD, tmp_path)
    assert "ctest" in stacks.verify_command(BUILD, tmp_path)
    cargo = tmp_path / "rust"
    write(cargo, "Cargo.toml", "[package]\nname='x'\n")
    assert stacks.verify_command(BUILD, cargo) == "CARGO_TARGET_DIR=/tmp/agentos-cargo cargo test --offline"


def test_python_and_dotnet_keep_fixed_commands(tmp_path):
    assert stacks.verify_command(stacks.get("python"), tmp_path) == stacks.PYTEST_VERIFY
    assert stacks.verify_command(stacks.get("csharp"), tmp_path) == "agentos-dotnet test"


class Model:
    """Пишет файл, затем всё время вызывает finish."""

    def __init__(self, files):
        self.cfg = Config.model_validate({"roles": {"coder": {"model": "f"}, "heavy": {"model": "f"}},
                                          "sandbox": {"mode": "docker"}})
        self.files, self.calls, self.prompts = files, 0, []

    def role(self, _name):
        return self.cfg.roles["coder"]

    def chat(self, role, messages, tools=None, schema=None, **_kwargs):
        self.prompts.append(messages)
        if schema is not None:
            return ChatResult(role, "f", "{}", parsed=schema.model_validate({"pass": True, "issues": []}))
        self.calls += 1
        message = {"role": "assistant", "content": ""}
        if self.calls == 2:
            message["tool_calls"] = [{"function": {"name": "write_file", "arguments": {"path": path, "content": text}}}
                                     for path, text in self.files.items()]
        elif self.calls > 2:
            message["tool_calls"] = [{"function": {"name": "finish", "arguments": {"success": True, "summary": "ok"}}}]
        return ChatResult(role, "f", "", raw={"message": message})


def executor_factory(runs, exit_code=0):
    class Executor(DockerExecutor):
        def __init__(self, ws):
            super().__init__(ws, "agentos-sandbox:node")

        def run(self, cmd, timeout_s):
            runs.append(cmd)
            return ExecResult(exit_code, "ok", "")
    return Executor


def test_node_without_test_script_is_unverified_not_green(tmp_path):
    runs = []
    model = Model({"index.js": "console.log(1)\n", "package.json": json.dumps({"name": "x"})})
    service = TaskService(model, tmp_path / "data")
    task = service.run("Node", executor_factory=executor_factory(runs), stack="node", use_memory=False,
                       max_steps=8, max_verify_attempts=2)
    assert service.store.task(task)["status"] == "unverified"
    assert not any("pytest" in cmd or "npm test" in cmd for cmd in runs)
    hints = [m["content"] for p in model.prompts for m in p if m["role"] == "user" and "Проверка не задана" in m["content"]]
    assert hints and "scripts" in hints[0]


def test_node_with_test_script_runs_npm_test_without_python_critic(tmp_path):
    runs = []
    model = Model({"index.js": "module.exports = 1\n",
                   "package.json": json.dumps({"scripts": {"test": "node --test"}})})
    service = TaskService(model, tmp_path / "data")
    task = service.run("Node", executor_factory=executor_factory(runs), stack="node", use_memory=False, max_steps=6)
    assert service.store.task(task)["status"] == "done"
    assert runs == ["npm test --silent"]


def test_failing_npm_test_is_not_done(tmp_path):
    runs = []
    model = Model({"package.json": json.dumps({"scripts": {"test": "node --test"}})})
    service = TaskService(model, tmp_path / "data")
    task = service.run("Node", executor_factory=executor_factory(runs, exit_code=1), stack="node",
                       use_memory=False, max_steps=8, max_verify_attempts=2)
    assert service.store.task(task)["status"] == "verify_failed"


@pytest.mark.parametrize("text", ["React SPA", "express api", "приложение на React"])
def test_react_and_express_get_node_readme(tmp_path, text):
    ensure_delivery_files(Workspace(tmp_path), text)
    assert "npm install && npm start" in (tmp_path / "README.md").read_text(encoding="utf-8")
