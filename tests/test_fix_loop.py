"""T19.9: цикл исправления — таксономия на записанных логах, сводки, смена роли, самопроверка, критерии."""

import json
from pathlib import Path

import pytest

from agentos.agent.critic import Verdict, apply_criteria, review_step, split_criteria
from agentos.agent.engine import SELF_CHECK, TaskService
from agentos.agent.orchestrator import Spec
from agentos.core import failures, stacks
from agentos.core.config import Config
from agentos.core.router import ChatResult
from agentos.tools import ToolRegistry, Workspace
from agentos.tools.fs import register_fs_tools
from agentos.tools.sandbox import ExecResult, Executor

LOGS = Path(__file__).parent / "data" / "failures"
KEY_LINES = {
    "assertion": "FAILED test_app.py::test_total",
    "syntax": "SyntaxError: expected ':'",
    "import": "ModuleNotFoundError: No module named 'requestz'",
    "name": "NameError: name 'summ' is not defined",
    "attribute": "AttributeError: 'list' object has no attribute 'summ'",
    "type": "TypeError",
    "no_tests": "no tests ran",
    "network": "Temporary failure in name resolution",
    "read_only": "Read-only file system",
}


@pytest.mark.parametrize("name", sorted(KEY_LINES))
def test_recorded_logs_classified_and_summarized(name):
    text = (LOGS / f"{name}.txt").read_text(encoding="utf-8")
    assert failures.classify(text).name == name
    summary = failures.summarize(text)
    assert KEY_LINES[name] in summary
    if len(text) > 600:
        assert len(summary) < len(text)
    message = failures.feedback(text)
    assert message.startswith(f"Тип ошибки: {failures.classify(text).title} [{name}]")


def test_recorded_logs_cover_every_python_class():
    assert {path.stem for path in LOGS.glob("*.txt")} == set(KEY_LINES)


@pytest.mark.parametrize(("text", "kind"), [
    ("", "timeout"),
    ("MemoryError\n", "memory"),
    ("код возврата: 137\nKilled\n", "memory"),
    ("app.py:3:1: F401 [*] `os` imported but unused\nFound 1 error.\n", "lint"),
    ("src/main.rs:4:5: error[E0308]: mismatched types\n", "type"),
    ("src/lib.rs:2:1: error[E0425]: cannot find value\n", "compile"),
    ("main.c:3:5: error: expected ';' before 'return'\n", "compile"),
    ("Error: Cannot find module 'express'\n", "import"),
    ("src/a.ts(3,1): error TS2304: Cannot find name 'x'.\n", "compile"),
    ("что-то странное\n", "unknown"),
])
def test_synthetic_classes(text, kind):
    assert failures.classify(text, timed_out=kind == "timeout").name == kind


def test_summary_is_bounded_and_falls_back_to_tail():
    noisy = "\n".join(f"E   assert {index} == {index + 1}" for index in range(1000))
    summary = failures.summarize(noisy)
    assert len(summary) <= 2100 and "строк сводки обрезано" in summary
    assert failures.summarize("просто текст без ошибок") == "просто текст без ошибок"
    assert failures.summarize("") == "(вывода нет)"


def test_python_feedback_is_short_not_json():
    text = (LOGS / "assertion.txt").read_text(encoding="utf-8")
    message = stacks.failure_feedback(stacks.require("python"), text)
    assert "stdout" not in message and "exit_code" not in message and "[assertion]" in message
    assert "[timeout]" in stacks.failure_feedback(stacks.require("python"), "", timed_out=True)


def test_rewrite_with_identical_content_is_rejected(tmp_path):
    reg = ToolRegistry()
    register_fs_tools(reg, Workspace(tmp_path))
    assert reg.call("write_file", {"path": "a.py", "content": "x = 1\n"}).ok
    same = reg.call("write_file", {"path": "a.py", "content": "x = 1\n"})
    assert not same.ok and "изменений нет" in same.output
    assert reg.call("write_file", {"path": "a.py", "content": "x = 2\n"}).ok
    assert (tmp_path / "a.py").read_text(encoding="utf-8") == "x = 2\n"


# ---------- сценарии движка ----------

@pytest.fixture(autouse=True)
def critic_passes(monkeypatch):
    monkeypatch.setattr("agentos.agent.critic.review_step", lambda *a, **k: Verdict.model_validate({"pass": True}))


class Scripted:
    """Модель по списку ходов; после списка — finish."""

    def __init__(self, turns, roles=("coder", "heavy")):
        self.cfg = Config.model_validate({"roles": {name: {"model": name} for name in roles}})
        self.turns, self.roles_seen, self.prompts = list(turns), [], []

    def role(self, name):
        return self.cfg.roles[name]

    def chat(self, role, messages, tools=None, **kwargs):
        self.roles_seen.append(role)
        self.prompts.append(list(messages))
        calls = self.turns.pop(0) if self.turns else [("finish", {"success": True, "summary": "ok"})]
        message = {"role": "assistant", "content": "",
                   "tool_calls": [{"function": {"name": n, "arguments": a}} for n, a in calls]}
        return ChatResult(role, role, "", raw={"message": message})


class Passing(Executor):
    def __init__(self, ws):
        self.ws, self.commands = ws, []

    def run(self, cmd, timeout_s):
        self.commands.append(cmd)
        return ExecResult(0, "1 passed in 0.01s\n", "")


WRITE = [("write_file", {"path": "app.py", "content": "def f():\n    return 1\n"}),
         ("write_file", {"path": "test_app.py", "content": "from app import f\ndef test_f():\n    assert f() == 1\n"})]


def run(tmp_path, model, **options):
    service = TaskService(model, tmp_path / "data")
    task = service.run("Функция", executor_factory=Passing, workspace=tmp_path / "p", use_memory=False,
                       max_steps=options.pop("max_steps", 12), **options)
    with service.store.connection() as db:
        events = [(row["component"], json.loads(row["payload"])) for row in db.execute(
            "SELECT component, payload FROM events WHERE task_id=? ORDER BY sequence", (task,))]
    return service.store.task(task)["status"], events


def test_self_check_once_before_finish_without_tests(tmp_path):
    # Ход плана, затем запись и finish в одном ходе, без запуска тестов.
    model = Scripted([[], [*WRITE, ("finish", {"success": True, "summary": "ok"})]])
    status, events = run(tmp_path, model)
    assert status == "done"
    assert len([1 for name, _ in events if name == "self_check"]) == 1
    reminded = [m for prompt in model.prompts for m in prompt if m.get("role") == "tool" and m.get("content") == SELF_CHECK]
    assert reminded


def test_no_self_check_when_tests_were_run_or_verify_is_explicit(tmp_path):
    model = Scripted([[], [*WRITE, ("run_command", {"cmd": "python -m pytest -q"}),
                           ("finish", {"success": True, "summary": "ok"})]])
    status, events = run(tmp_path / "ran", model, autonomy="autonomous-in-sandbox")
    assert status == "done" and not [1 for name, _ in events if name == "self_check"]
    explicit = Scripted([[], [*WRITE, ("finish", {"success": True, "summary": "ok"})]])
    status, events = run(tmp_path / "explicit", explicit, verify="true")
    assert status == "done" and not [1 for name, _ in events if name == "self_check"]


def test_loop_on_same_action_switches_to_stronger_role(tmp_path):
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "notes.txt").write_text("x\n", encoding="utf-8")
    same = [("list_dir", {"path": "."})]
    model = Scripted([[], same, same, same, same, same, WRITE, [("run_command", {"cmd": "python -m pytest -q"})]])
    status, events = run(tmp_path, model, max_steps=14)
    changes = [payload for name, payload in events if name == "strategy_change"]
    assert changes and changes[0] == {"strategy": "escalate", "reason": "loop", "role": "coder", "to_role": "heavy"}
    assert model.roles_seen[-1] == "heavy" and status == "done"


# ---------- Critic и критерии ----------

def test_split_criteria():
    assert split_criteria("- сумма списка\n- пустой список даёт 0; отрицательные числа\n\n2) README") == [
        "сумма списка", "пустой список даёт 0", "отрицательные числа", "README"]
    assert split_criteria("") == []


def test_apply_criteria_fails_on_unmet_or_missing():
    criteria = ["сумма списка", "пустой список даёт 0"]
    unmet = apply_criteria(Verdict.model_validate({"pass": True, "criteria": [
        {"criterion": "сумма списка", "met": True, "evidence": "app.py:2"},
        {"criterion": "пустой список даёт 0", "met": False, "evidence": "нет теста"}]}), criteria)
    assert not unmet.passed and "Критерий не выполнен: пустой список даёт 0" in unmet.issues[0].description
    missing = apply_criteria(Verdict.model_validate({"pass": True, "criteria": [
        {"criterion": "сумма списка", "met": True}]}), criteria)
    assert not missing.passed and "Критерий не проверен: пустой список даёт 0" in missing.issues[0].description
    full = apply_criteria(Verdict.model_validate({"pass": True, "criteria": [
        {"criterion": c, "met": True} for c in criteria]}), criteria)
    assert full.passed and not full.issues
    legacy = apply_criteria(Verdict.model_validate({"pass": True}), criteria)
    assert legacy.passed  # старый ответ без разбора — как раньше


def test_review_step_lists_criteria_separately(tmp_path):
    seen = {}

    class Router:
        def chat(self, role, messages, schema=None, **kwargs):
            seen["messages"] = messages
            return ChatResult(role, "m", "{}", parsed=schema.model_validate({"pass": True, "criteria": [
                {"criterion": "сумма", "met": True}, {"criterion": "README", "met": False, "evidence": "нет файла"}]}))

    verdict = review_step(Spec(goal="g", acceptance_criteria=["сумма; README"]), "diff", tmp_path, Passing(None),
                          Router(), require_tests=False, stack=stacks.require("node"))
    assert "1. сумма\n2. README" in seen["messages"][1]["content"]
    assert "criteria" in seen["messages"][0]["content"]
    assert not verdict.passed and any("README" in issue.description for issue in verdict.issues)
