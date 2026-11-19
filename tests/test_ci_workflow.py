"""Проверки структуры CI workflow и локального помощника."""

from pathlib import Path

import yaml


def test_ci_workflow_keeps_required_jobs_and_images():
    workflow_path = Path(__file__).parents[1] / ".github" / "workflows" / "ci.yml"
    workflow = yaml.load(workflow_path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)

    assert set(workflow["on"]) == {"push", "pull_request"}
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["concurrency"]["cancel-in-progress"] == "true"
    test_job = workflow["jobs"]["test"]
    assert test_job["strategy"]["matrix"]["python-version"] == ["3.11", "3.12"]
    assert any("ruff check . --output-format=github" in step.get("run", "")
               for step in test_job["steps"])

    sandbox = workflow["jobs"]["sandbox"]
    built_images = {
        step["with"]["tags"]: step["with"]["file"]
        for step in sandbox["steps"]
        if step.get("uses") == "docker/build-push-action@v6"
    }
    assert built_images == {
        "agentos-sandbox:py": "sandbox/Dockerfile",
        "agentos-sandbox:node": "sandbox/Dockerfile.node",
        "agentos-sandbox:build-tools": "sandbox/Dockerfile.build-tools",
        "agentos-sandbox:dotnet": "sandbox/Dockerfile.dotnet",
        "agentos-sandbox:3d": "sandbox/Dockerfile.3d",
    }
    commands = [step.get("run", "") for step in sandbox["steps"]]
    assert any("agentos sandbox check --all" in command for command in commands)
    assert any("pytest -q -m docker integration_tests -p no:randomly" in command
               for command in commands)
    assert any(step.get("if") == "failure()" and step.get("uses") == "actions/upload-artifact@v4"
               for step in sandbox["steps"])


def test_ci_local_script_exists_with_shebang():
    script = Path(__file__).parents[1] / "scripts" / "ci_local.sh"
    assert script.is_file()
    assert script.open("rb").readline().startswith(b"#!")