"""T18.7: панель и CLI для стеков C# и Unity."""

import json

import pytest
from fastapi.testclient import TestClient

from agentos import cli, panel_system
from agentos.config import Config
from agentos.panel import create_app
from agentos.paths import ProjectPathError

HEADERS = {"Authorization": "Bearer test-token", "Host": "localhost"}


class FakeRouter:
    cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}}, "unity": {"version": "2022.3.20f1"}})


@pytest.fixture
def app(tmp_path):
    return create_app(FakeRouter(), tmp_path / "data", token="test-token")


def test_stacks_api_lists_csharp_and_unity_with_reference_status(app):
    body = TestClient(app).get("/stacks", headers=HEADERS).json()
    titles = {item["name"]: item["title"] for item in body["stacks"]}
    assert titles["csharp"] == "C# (.NET)" and titles["unity"] == "Unity (C#)"
    assert {"csharp", "unity"} <= set(body["templates"])
    assert body["unity"]["version"] == "2022.3.20f1"
    assert body["unity"]["references"]["source"] == "stubs"
    assert body["unity"]["references"]["game_behavior_checked"] is False


def test_tasks_accept_new_stacks_and_validate_unity_version(app):
    client = TestClient(app)
    for payload in ({"stack": "csharp"}, {"stack": "unity", "unity_version": "2022.3.20f1"},
                    {"stack": "unity", "unity_version": "6000.0"}):
        response = client.post("/tasks", headers=HEADERS, json={"request": "x", **payload})
        assert response.status_code == 200, response.text
    task = response.json()["id"]
    with app.state.worker.store.connection() as db:
        options = json.loads(db.execute("SELECT options FROM panel_jobs WHERE task_id=?", (task,)).fetchone()[0])
    assert options["stack"] == "unity" and options["unity_version"] == "6000.0"
    for bad in ("latest", "2022", "2022.3; rm -rf /", "../2022.3"):
        assert client.post("/tasks", headers=HEADERS,
                           json={"request": "x", "stack": "unity", "unity_version": bad}).status_code == 422


def test_system_section_shows_unity_reference_source(app, monkeypatch):
    monkeypatch.setattr(panel_system, "ollama_ready", lambda router: True)
    monkeypatch.setattr(panel_system, "docker_ready", lambda: "ok")
    monkeypatch.setattr(panel_system, "image_present", lambda name: True)
    monkeypatch.setattr(panel_system, "installed_roles", lambda router: {"coder": True})
    services = {item["id"]: item for item in TestClient(app).get("/system/status", headers=HEADERS).json()["services"]}
    refs = services["unity_refs"]
    assert refs["state"] == "warn" and refs["detail"].startswith("заглушки:")
    assert "unity.managed_path" in refs["fix"] and "allow_mount" in refs["fix"]


@pytest.mark.parametrize("template, expected", [
    ("unity", "Assets/Scripts/Player/PlayerMover.cs"),
    ("csharp", "Unity2.Tests/GreetingTests.cs"),
])
def test_project_api_creates_new_templates(app, tmp_path, monkeypatch, template, expected):
    parent = tmp_path / "drive"
    folder = parent / "unity2"
    folder.mkdir(parents=True)

    def fake_path(value, **kwargs):
        if value == r"D:\games\unity2":
            return folder
        if value == r"D:\games":
            return parent
        raise ProjectPathError("Недопустимый путь")

    for module in ("agentos.panel", "agentos.project"):
        monkeypatch.setattr(f"{module}.to_wsl_path", fake_path)
        monkeypatch.setattr(f"{module}.to_windows_path",
                            lambda path: r"D:\games\unity2" if path == folder else r"D:\games")
    app.state.worker.projects.allow_root(r"D:\games")
    response = TestClient(app).post("/projects", headers=HEADERS, json={
        "path": r"D:\games\unity2", "name": "unity2", "mode": "mirror", "template": template})
    assert response.status_code == 200, response.text
    assert (folder / expected).is_file()
    settings = (folder / ".agentos" / "project.yaml").read_text(encoding="utf-8")
    assert ("unity_version: \"2022.3.20f1\"" in settings) == (template == "unity")
    work = folder.parent.parent / "data" / "projects"
    copied = [path.relative_to(work).as_posix() for path in work.rglob("*") if path.is_file() and "work" in path.parts]
    assert any(path.endswith(expected) for path in copied)
    if template == "unity":
        assert not any("/.agentos/" in path or path.endswith("README.md") for path in copied)
    unknown = TestClient(app).post("/projects", headers=HEADERS, json={
        "path": r"D:\games\unity2", "name": "x", "template": "cpp"})
    assert unknown.status_code == 400


def test_cli_project_add_accepts_unity_and_csharp(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "cmd_project", lambda router, args: calls.append(args.template) or 0)
    monkeypatch.setattr(cli, "load_config", lambda path=None: FakeRouter.cfg)
    monkeypatch.setattr(cli, "Router", lambda cfg: object())
    for template in ("unity", "csharp"):
        cli.main(["project", "add", r"D:\games\x", "--name", "x", "--template", template])
    assert calls == ["unity", "csharp"]
    with pytest.raises(SystemExit):
        cli.main(["project", "add", r"D:\games\x", "--name", "x", "--template", "cpp"])
