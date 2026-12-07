"""T18.1: единый реестр стеков и неизменное поведение старых стеков."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agentos.agent.critic import review_commands
from agentos.agent.delivery import ensure_delivery_files
from agentos.core import stacks
from agentos.core.config import Config
from agentos.panel.panel import create_app
from agentos.tools import Workspace
from agentos.tools.sandbox import image_for_stack

ROOT = Path(__file__).parents[1] / "agentos"
HEADERS = {"Authorization": "Bearer test-token", "Host": "localhost"}


def legacy_image_for_stack(stack: str, python_image: str = "agentos-sandbox:py") -> str:
    """Дословная копия логики до T18.1 — эталон поведения старых стеков."""
    text = stack.lower()
    if any(word in text for word in ("3d", "blender", "openscad", "cadquery")):
        return "agentos-sandbox:3d"
    if any(word in text for word in ("node", "javascript", "typescript", "react", "express")):
        return "agentos-sandbox:node"
    if any(word in text for word in ("c++", "c/c++", "cmake", "rust", "build-tools")):
        return "agentos-sandbox:build-tools"
    return python_image


LEGACY_TEXTS = ["python", "node", "build-tools", "", "Python 3.12 + FastAPI", "Node.js и TypeScript",
                "React SPA", "express api", "C++ и CMake", "c/c++", "Rust CLI", "Blender 3D", "OpenSCAD",
                "cadquery деталь", "go", "Flask", "pytest", "Python CLI для 3D-принтера", "javascript"]


@pytest.mark.parametrize("text", LEGACY_TEXTS)
def test_image_selection_matches_legacy(text):
    assert image_for_stack(text) == legacy_image_for_stack(text)
    assert image_for_stack(text, "custom:py") == legacy_image_for_stack(text, "custom:py")


def test_old_stacks_keep_verify_review_and_templates():
    # Python без изменений. node и build-tools до T19.0 ошибочно запускали pytest
    # (решение владельца после S18): их проверка проверяется в tests/test_verify_detect.py.
    stack = stacks.require("python")
    assert stack.verify == "python -m pytest -q -p no:cacheprovider"
    assert stack.tests == "pytest" and stack.review == "python"
    for name in ("node", "build-tools"):
        assert stacks.require(name).verify.startswith("detect:") and stacks.require(name).review == "none"
    assert set(stacks.templates()) >= {"empty", "python", "node"}
    assert stacks.passed_count(stacks.get("python"), "===== 3 passed in 0.1s") == 3
    root = Path("/nonexistent")
    assert review_commands(root, True) == review_commands(root, True, stacks.get("python")) \
        == ["ruff check .", "python -m pytest -q"]


def test_build_images_contain_legacy_set():
    images = dict(stacks.build_images("agentos-sandbox:py", True))
    legacy = {"agentos-sandbox:py": "Dockerfile", "agentos-sandbox:node": "Dockerfile.node",
              "agentos-sandbox:build-tools": "Dockerfile.build-tools", "agentos-sandbox:3d": "Dockerfile.3d"}
    assert {key: images[key] for key in legacy} == legacy
    assert stacks.build_images("agentos-sandbox:py", False) == [("agentos-sandbox:py", "Dockerfile")]


def test_unknown_and_planned_stacks_give_clear_errors():
    with pytest.raises(stacks.UnknownStack, match="Неизвестный стек «go»"):
        stacks.require("go")
    with pytest.raises(stacks.StackNotImplemented, match="не реализован"):
        stacks.require("cpp")
    with pytest.raises(stacks.UnknownStack, match="не используется для кодовых задач"):
        stacks.require("3d")
    with pytest.raises(ValueError, match="Неизвестный шаблон"):
        stacks.stack_for_template("cpp")
    assert "cpp" not in [stack.name for stack in stacks.panel_stacks()]


def test_delivery_readme_follows_registry(tmp_path):
    for stack, expected in (("node", "npm install && npm start"), ("python", "Смотрите точку входа")):
        root = tmp_path / stack
        root.mkdir()
        ensure_delivery_files(Workspace(root), stack)
        assert expected in (root / "README.md").read_text(encoding="utf-8")


class FakeRouter:
    cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}}})


def test_panel_uses_registry_for_stacks(tmp_path):
    client = TestClient(create_app(FakeRouter(), tmp_path / "data", token="test-token"))
    body = client.get("/stacks", headers=HEADERS).json()
    names = [item["name"] for item in body["stacks"]]
    assert names[-1] == "python" and {"python", "node", "build-tools"} <= set(names)
    assert "cpp" not in names and "3d" not in names
    assert "cpp" in [item["name"] for item in body["planned"]]
    for stack in ("python", "node", "build-tools"):
        assert client.post("/tasks", headers=HEADERS, json={"request": "x", "stack": stack}).status_code == 200
    unknown = client.post("/tasks", headers=HEADERS, json={"request": "x", "stack": "go"})
    assert unknown.status_code == 400 and "Неизвестный стек «go»" in unknown.json()["detail"]
    planned = client.post("/tasks", headers=HEADERS, json={"request": "x", "stack": "cpp"})
    assert planned.status_code == 400 and "не реализован" in planned.json()["detail"]


def test_no_second_stack_list_in_code():
    """Имена стеков и образы кодовых стеков упоминаются только в stacks.py."""
    pattern = re.compile(r"""["'](?:build-tools|agentos-sandbox:(?:node|build-tools|dotnet))["']"""
                         r"""|\{\s*["']empty["']\s*,\s*["']python["']|pattern="\^\((?:empty\|)?python\|node""")
    offenders = []
    for path in [*ROOT.rglob("*.py"), *(ROOT / "panel" / "static").glob("*.js")]:
        if path.name == "stacks.py" or "__pycache__" in path.parts:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                offenders.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()}")
    assert offenders == []
    code_js = (ROOT / "panel" / "static" / "code.js").read_text(encoding="utf-8")
    assert "api('/stacks')" in code_js and "'node'" not in code_js
