"""T19.7: CI — параллельный основной прогон, кэши, последовательный Docker, маркер slow."""

from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]


def workflow():
    return yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))


def commands(job):
    return [step.get("run", "") for step in job["steps"]]


def test_main_job_parallel_with_time_limit_and_pip_cache():
    job = workflow()["jobs"]["test"]
    assert job["timeout-minutes"] <= 5
    runs = commands(job)
    assert "pytest -q -m 'not live and not docker' -n auto" in runs
    assert "ruff check . --output-format=github" in runs
    assert "python scripts/check_state.py" in runs
    setup = next(step for step in job["steps"] if step.get("uses", "").startswith("actions/setup-python"))
    assert setup["with"]["cache"] == "pip" and setup["with"]["cache-dependency-path"] == "pyproject.toml"


def test_docker_job_caches_layers_and_runs_serially():
    job = workflow()["jobs"]["sandbox"]
    build = next(step for step in job["steps"] if step.get("uses", "").startswith("docker/build-push-action"))
    assert build["with"]["cache-from"].startswith("type=gha") and build["with"]["load"] is True
    assert build["with"]["push"] is False
    docker_runs = [run for run in commands(job) if "integration_tests" in run]
    expected = "set -o pipefail\npytest -q -m docker integration_tests -p no:randomly 2>&1 | tee ci-logs/docker-pytest.log\n"
    assert docker_runs == [expected]
    assert not any("pytest -n " in run for run in docker_runs)


def test_dev_dependencies_and_slow_marker_registered():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "pytest-xdist" in text and "pytest-randomly" in text and '"slow:' in text