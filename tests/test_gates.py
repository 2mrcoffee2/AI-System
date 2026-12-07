"""T19.5: ступени проверки и смена стратегии на записанных сценариях pytest."""

import json

import pytest

from agentos.agent import gates
from agentos.agent.engine import TaskService
from agentos.core import stacks
from agentos.core.config import Config
from agentos.core.router import ChatResult
from agentos.tools.sandbox import ExecResult, Executor

PY = stacks.require("python")

# Записанные выводы pytest (сокращены до значимых строк).
FAIL_SUM = ("F.                                                                       [100%]\n"
            "=================================== FAILURES ===================================\n"
            "___________________________________ test_sum ___________________________________\n"
            "    def test_sum():\n>       assert total([1, 2]) == 3\n"
            "E       assert 2 == 3\nE        +  where 2 = total([1, 2])\n\n"
            "tests/test_calc.py:4: AssertionError\n"
            "=========================== short test summary info ============================\n"
            "FAILED tests/test_calc.py::test_sum - assert 2 == 3\n1 failed, 1 passed in 0.03s\n")
FAIL_OTHER = FAIL_SUM.replace("test_sum", "test_mean").replace("2 == 3", "1 == 7")
PASS = "..                                                                       [100%]\n2 passed in 0.02s\n"
SYNTAX = ('  File "calc.py", line 3\n    def total(values)\n                     ^\n'
          "SyntaxError: expected ':'\n")


def test_fast_command_only_changed_python_files(tmp_path):
    (tmp_path / "calc.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "notes.md").write_text("x\n", encoding="utf-8")
    command = gates.fast_command(PY, tmp_path, ["calc.py", "notes.md", "gone.py"])
    assert "calc.py" in command and "notes.md" not in command and "gone.py" not in command
    assert "ruff check --no-cache --select E9,F63,F7,F82" in command and "py_compile" not in command
    assert gates.fast_command(PY, tmp_path, ["notes.md"]) is None
    assert gates.fast_command(stacks.require("node"), tmp_path, ["calc.py"]) is None


def test_targeted_tests_previous_failures_first(tmp_path):
    (tmp_path / "tests").mkdir()
    for name in ("tests/test_calc.py", "tests/test_io.py", "calc.py", "io_utils.py"):
        (tmp_path / name).write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "test_calc.py").write_text("x\n", encoding="utf-8")
    selected = gates.targeted_tests(PY, tmp_path, ["calc.py", "tests/test_io.py"],
                                    ["tests/test_io.py::test_read", "tests/removed.py::test_x"])
    assert selected == ["tests/test_io.py::test_read", "tests/test_calc.py", "tests/test_io.py"]
    command = gates.targeted_command(selected)
    assert command.startswith("python -m pytest -q -p no:cacheprovider tests/test_io.py::test_read ")
    assert gates.targeted_command([]) is None


def test_failed_tests_and_signature_from_recorded_logs():
    assert gates.failed_tests(FAIL_SUM) == ["tests/test_calc.py::test_sum"]
    assert gates.failed_tests("ERROR tests/test_x.py - ImportError\n") == ["tests/test_x.py"]
    # Время и адреса не меняют отпечаток; другая ошибка — меняет.
    assert gates.signature("full", FAIL_SUM) == gates.signature("full", FAIL_SUM.replace("0.03s", "0.91s"))
    assert gates.signature("full", FAIL_SUM) != gates.signature("full", FAIL_OTHER)
    assert gates.signature("full", FAIL_SUM) != gates.signature("targeted", FAIL_SUM)


def test_loop_guard_order():
    guard = gates.LoopGuard()
    assert [guard.record("a"), guard.record("a"), guard.record("b"), guard.record("b"), guard.record("b")] == [1, 2, 1, 2, 3]
    assert guard.next_strategy(can_escalate=True) == "escalate"
    assert guard.next_strategy(can_escalate=True) == "fresh"
    assert guard.next_strategy(can_escalate=True) == "clarify"
    assert gates.LoopGuard().next_strategy(can_escalate=False) == "fresh"


# ---------- сценарии движка ----------

@pytest.fixture(autouse=True)
def critic_passes(monkeypatch):
    from agentos.agent.critic import Verdict

    monkeypatch.setattr("agentos.agent.critic.review_step", lambda *a, **k: Verdict.model_validate({"pass": True}))


class Model:
    """Каждый ход правит файлы (результат меняется) и сразу вызывает finish — запуск проверки."""

    def __init__(self, roles=("coder", "heavy")):
        self.cfg = Config.model_validate({"roles": {name: {"model": name} for name in roles}})
        self.step = 0
        self.roles_seen = []
        self.prompts = []

    def role(self, name):
        return self.cfg.roles[name]

    def chat(self, role, messages, tools=None, **kwargs):
        self.roles_seen.append(role)
        self.prompts.append(list(messages))
        self.step += 1
        files = [("write_file", {"path": "calc.py", "content": f"def total(values):\n    return {self.step}\n"}),
                 ("write_file", {"path": "tests/test_calc.py",
                                 "content": "from calc import total\ndef test_sum():\n    assert total([1, 2]) == 3\n"}),
                 ("finish", {"success": True, "summary": "готово"})]
        message = {"role": "assistant", "content": "",
                   "tool_calls": [{"function": {"name": n, "arguments": a}} for n, a in files]}
        return ChatResult(role, role, "", raw={"message": message})


class Scripted(Executor):
    """Отвечает по ступени: fast — python -c, targeted — pytest с аргументами, иначе — полный набор."""

    def __init__(self, ws, answers):
        self.ws, self.answers, self.commands = ws, answers, []

    def run(self, cmd, timeout_s):
        self.commands.append(cmd)
        stage = ("fast" if cmd.startswith("python -c") else
                 "targeted" if cmd.startswith("python -m pytest -q -p no:cacheprovider ") else "full")
        script = self.answers[stage]
        output = script.pop(0) if isinstance(script, list) and len(script) > 1 else (
            script[0] if isinstance(script, list) else script)
        return ExecResult(0 if output in {PASS, ""} else 1, output, "")


def run_task(tmp_path, answers, *, max_steps=12, roles=("coder", "heavy")):
    model = Model(roles)
    holder = {}

    def factory(ws):
        holder["executor"] = Scripted(ws, answers)
        return holder["executor"]

    service = TaskService(model, tmp_path / "data")
    task = service.run("Сумма", executor_factory=factory, workspace=tmp_path / "p", use_memory=False,
                       max_steps=max_steps, autonomy="autonomous-in-sandbox")
    with service.store.connection() as db:
        events = [(row["component"], json.loads(row["payload"])) for row in db.execute(
            "SELECT component, payload FROM events WHERE task_id=? ORDER BY sequence", (task,))]
    return service.store.task(task)["status"], events, holder["executor"], model


def kinds(events, kind):
    return [payload for name, payload in events if name == kind]


def test_done_only_after_full_suite_and_critic(tmp_path):
    status, events, _, _ = run_task(tmp_path, {"fast": "", "targeted": PASS, "full": PASS})
    assert status == "done"
    order = [payload["gate"] for payload in kinds(events, "gate")]
    assert order == ["fast", "targeted", "full"]
    names = [name for name, _ in events]
    assert names.index("final_review") > max(i for i, name in enumerate(names) if name == "gate")


def test_done_unreachable_when_full_suite_fails_even_if_early_gates_pass(tmp_path):
    status, events, _, _ = run_task(tmp_path, {"fast": "", "targeted": PASS, "full": [FAIL_SUM, FAIL_OTHER, FAIL_SUM]})
    assert status == "verify_failed"
    assert not kinds(events, "final_review")
    assert all(payload["gate"] != "full" or not payload["ok"] for payload in kinds(events, "gate"))


def test_syntax_error_stops_before_tests(tmp_path):
    status, events, executor, _ = run_task(tmp_path, {"fast": [SYNTAX, ""], "targeted": PASS, "full": PASS})
    assert status == "done"
    gate_log = [(payload["gate"], payload["ok"]) for payload in kinds(events, "gate")]
    assert gate_log[0] == ("fast", False) and gate_log[1] == ("fast", True)
    full = [cmd for cmd in executor.commands
            if not cmd.startswith(("python -c", "python -m pytest -q -p no:cacheprovider "))]
    assert len(full) == 1  # полный набор — один раз, после исправления синтаксиса


def test_previously_failing_tests_run_first(tmp_path):
    status, _, executor, _ = run_task(tmp_path, {"fast": "", "targeted": PASS, "full": [FAIL_SUM, PASS]})
    assert status == "done"
    targeted = [cmd for cmd in executor.commands if cmd.startswith("python -m pytest -q -p no:cacheprovider ")]
    assert "tests/test_calc.py::test_sum" not in targeted[0]
    assert targeted[1].split("cacheprovider ")[1].startswith("tests/test_calc.py::test_sum ")


@pytest.mark.slow
def test_three_identical_failures_change_strategy_then_ask_human(tmp_path):
    status, events, _, model = run_task(tmp_path, {"fast": "", "targeted": FAIL_SUM, "full": PASS}, max_steps=40)
    changes = kinds(events, "strategy_change")
    assert [change["strategy"] for change in changes] == ["escalate", "fresh", "clarify"]
    assert changes[0]["role"] == "coder" and changes[0]["to_role"] == "heavy"
    assert status == "stuck" and "Уточните" in kinds(events, "clarification")[0]["question"]
    # Ходы до эскалации — coder, после — heavy; свежий контекст начинается с системного и запроса.
    first_heavy = model.roles_seen.index("heavy")
    assert set(model.roles_seen[:first_heavy]) <= {"coder"} and set(model.roles_seen[first_heavy:]) == {"heavy"}
    fresh = next(prompt for prompt in model.prompts if any("контекст сброшен" in str(m.get("content")) for m in prompt))
    # Системное, исходный запрос, пометка о смене стратегии и последний провал — без прежней истории.
    assert [m["role"] for m in fresh] == ["system", "user", "user", "user"]
    assert fresh[1]["content"].startswith("Сумма") and "Проверка НЕ пройдена" in fresh[3]["content"]


@pytest.mark.slow
def test_without_stronger_role_fresh_context_comes_first(tmp_path):
    _, events, _, _ = run_task(tmp_path, {"fast": "", "targeted": FAIL_SUM, "full": PASS},
                               max_steps=40, roles=("coder",))
    assert [change["strategy"] for change in kinds(events, "strategy_change")] == ["fresh", "clarify"]


def test_different_failures_keep_old_limit(tmp_path):
    answers = {"fast": "", "targeted": PASS, "full": [FAIL_SUM, FAIL_OTHER, FAIL_SUM, PASS]}
    status, events, _, _ = run_task(tmp_path, answers)
    assert status == "verify_failed" and not kinds(events, "strategy_change")
