import pytest

from agentos.agent.evals import (
    compare_eval_results,
    load_eval_task,
    save_eval_results,
    stage_eval,
    validate_reference,
    verify_hidden,
)
from agentos.tools.sandbox import ExecResult


def make_task(tmp_path):
    root = tmp_path / "sample"
    (root / "setup").mkdir(parents=True)
    (root / "hidden_tests").mkdir()
    (root / "task.md").write_text("Создайте файл result.py", encoding="utf-8")
    (root / "meta.yaml").write_text("verify: python -m pytest -q\n")
    (root / "setup" / "README.md").write_text("старт", encoding="utf-8")
    (root / "hidden_tests" / "test_result.py").write_text("def test_result(): assert True")
    return root


def test_loader_rejects_broken_task(tmp_path):
    with pytest.raises(ValueError, match="отсутствует"):
        load_eval_task(tmp_path)


def test_hidden_tests_are_staged_only_after_agent_finishes(tmp_path):
    task = load_eval_task(make_task(tmp_path))
    ws = stage_eval(task, tmp_path / "work")
    assert (ws.root / "README.md").is_file()
    assert not (ws.root / "hidden_tests").exists()

    class Executor:
        def run(self, cmd, timeout_s):
            assert (ws.root / "hidden_tests" / "test_result.py").is_file()
            return ExecResult(0, "1 passed", "")

    assert verify_hidden(task, ws, Executor()).exit_code == 0


def test_compare_finds_improvement_and_regression(tmp_path):
    first = save_eval_results([{"id": "a", "success": False}, {"id": "b", "success": True}],
                              tmp_path / "first.json")
    second = save_eval_results([{"id": "a", "success": True}, {"id": "b", "success": False}],
                               tmp_path / "second.json")
    assert compare_eval_results(first, second) == [
        {"id": "a", "before": False, "after": True},
        {"id": "b", "before": True, "after": False},
    ]


def test_reference_validation_uses_isolated_workspaces(tmp_path):
    task = load_eval_task(make_task(tmp_path))
    (task.root / "reference").mkdir()
    (task.root / "reference" / "result.py").write_text("VALUE = 1")
    roots = []

    class Executor:
        def __init__(self, ws):
            roots.append(ws.root)
            self.ws = ws

        def run(self, cmd, timeout_s):
            return ExecResult(0 if (self.ws.root / "result.py").exists() else 1, "", "")

    assert validate_reference(task, Executor) == (True, True)
    assert roots[0] != roots[1]
