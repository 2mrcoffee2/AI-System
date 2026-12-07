"""T19.0: определённые команды проверки работают в настоящих образах node и build-tools."""

import json

import pytest

from agentos.core import stacks
from agentos.tools import DockerExecutor, Workspace

pytestmark = pytest.mark.docker


def project(tmp_path, files):
    ws = Workspace(tmp_path / "work")
    for name, text in files.items():
        path = ws.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return ws


def run(ws, stack_name):
    stack = stacks.get(stack_name)
    command = stacks.verify_command(stack, ws.root)
    return DockerExecutor(ws, stack.image, read_only_workspace=True).run(command, 300)


def test_npm_test_passes_and_fails(tmp_path):
    files = {"package.json": json.dumps({"name": "x", "scripts": {"test": "node --test"}}),
             "sum.test.js": "const test = require('node:test');\nconst assert = require('node:assert');\n"
                            "test('sum', () => assert.strictEqual(1 + 1, 2));\n"}
    assert run(project(tmp_path / "ok", files), "node").exit_code == 0
    files["sum.test.js"] = files["sum.test.js"].replace("2)", "3)")
    assert run(project(tmp_path / "bad", files), "node").exit_code != 0


def test_make_and_cmake_build_in_tmp_copy(tmp_path):
    source = "#include <stdio.h>\nint main(void) { return 0; }\n"
    make = project(tmp_path / "make", {"main.c": source, "Makefile": "all:\n\tcc -o app main.c\ntest: all\n\t./app\n"})
    assert run(make, "build-tools").exit_code == 0
    assert not (make.root / "app").exists()
    cmake = project(tmp_path / "cmake", {"main.c": source, "CMakeLists.txt":
                                         "cmake_minimum_required(VERSION 3.20)\nproject(x C)\nadd_executable(app main.c)\n"
                                         "enable_testing()\nadd_test(NAME app COMMAND app)\n"})
    result = run(cmake, "build-tools")
    assert result.exit_code == 0, (result.stdout + result.stderr)[-2000:]
    broken = project(tmp_path / "broken", {"main.c": "int main(void) { return x; }\n",
                                           "Makefile": "all:\n\tcc -o app main.c\n"})
    assert run(broken, "build-tools").exit_code != 0
