import shlex
import sys

import pytest

from agentos.config import Config
from agentos.engine import TaskService, compact_history
from agentos.router import ChatResult
from agentos.tools.sandbox import ExecResult, LocalExecutor


@pytest.fixture(autouse=True)
def fake_critic(monkeypatch):
    """Независимая модель Critic проверяется отдельно от цикла задачи."""
    from agentos.critic import Verdict
    monkeypatch.setattr("agentos.critic.review_step", lambda *args, **kwargs: Verdict.model_validate({"pass": True}))

@pytest.mark.slow
def test_repair_loop(tmp_path):
    def calls(*items):
        return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": n, "arguments": a}} for n,a in items]}
    script = iter([
        {"role": "assistant", "content": "Создать и проверить"},
        calls(("write_file", {"path": "calc.py", "content": "def add(a,b): return a-b"}), ("write_file", {"path": "test_calc.py", "content": "from calc import add\ndef test_add(): assert add(2,3)==5"})),
        {"role": "assistant", "content": "Проверить"},
        calls(("edit_file", {"path": "calc.py", "old": "a-b", "new": "a+b"})),
        {"role": "assistant", "content": "Проверить снова"}])
    class Fake:
        cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}}})
        def chat(self, role, messages, **kwargs):
            msg = next(script)
            return ChatResult(role, "fake", msg['content'], raw={"message": msg})
    class TestExecutor(LocalExecutor):
        def run(self, cmd, timeout_s):
            executable = f'"{sys.executable}"' if sys.platform == "win32" else shlex.quote(sys.executable)
            return super().run(cmd.replace("python ", executable + " "), timeout_s)
    service = TaskService(Fake(), tmp_path / 'data')
    task = service.run('Создай сложение', executor_factory=TestExecutor,
                       confirm=lambda name, arguments: True)
    with service.store.connection() as db:
        assert db.execute('SELECT status FROM tasks WHERE id=?', (task,)).fetchone()[0] == 'done'
        results = db.execute("SELECT payload, result FROM actions WHERE payload LIKE '%verify%' ORDER BY rowid").fetchall()
    import json
    # T19.5: ошибку ловят точечные тесты; полный набор запускается, только когда ранние ступени прошли.
    assert [(json.loads(p)["gate"], json.loads(r)["exit_code"]) for p, r in results] == [
        ("fast", 0), ("targeted", 1), ("fast", 0), ("targeted", 0), ("full", 0)]


def test_finish_requires_successful_verification(tmp_path):
    finish = {"role": "assistant", "content": "", "tool_calls": [
        {"function": {"name": "finish", "arguments": {"summary": "готово", "success": True}}}
    ]}
    script = iter([{"role": "assistant", "content": "план"}, finish, finish])

    class Fake:
        cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}}})

        def chat(self, role, messages, **kwargs):
            msg = next(script)
            return ChatResult(role, "fake", msg["content"], raw={"message": msg})

    attempts = []

    class Executor:
        def __init__(self, ws):
            pass

        def run(self, cmd, timeout_s):
            attempts.append(cmd)
            return ExecResult(1 if len(attempts) == 1 else 0, "", "поправьте" if len(attempts) == 1 else "")

    service = TaskService(Fake(), tmp_path / "data")
    task = service.run("задача", verify="python -m pytest -q", executor_factory=Executor)
    with service.store.connection() as db:
        assert db.execute("SELECT status FROM tasks WHERE id=?", (task,)).fetchone()[0] == "done"
    assert attempts == ["python -m pytest -q"] * 2
    assert (service.root / "runs" / task / "snapshots.git").is_dir()


def test_budget_steps_status(tmp_path):
    class Fake:
        cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}}})

        def chat(self, role, messages, **kwargs):
            msg = {"role": "assistant", "content": "план"}
            return ChatResult(role, "fake", msg["content"], raw={"message": msg})

    class Executor:
        def __init__(self, ws):
            pass

        def run(self, cmd, timeout_s):
            return ExecResult(1, "", "ошибка")

    service = TaskService(Fake(), tmp_path / "data")
    task = service.run("задача", max_steps=1, max_verify_attempts=2, executor_factory=Executor)
    with service.store.connection() as db:
        assert db.execute("SELECT status FROM tasks WHERE id=?", (task,)).fetchone()[0] == "budget_steps"


def test_text_without_files_does_not_exhaust_verification_budget(tmp_path):
    class Fake:
        cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}}})

        def chat(self, role, messages, **kwargs):
            return ChatResult(role, "fake", "план", raw={"message": {"role": "assistant", "content": "план"}})

    attempts = []

    class Executor:
        def __init__(self, ws):
            pass

        def run(self, cmd, timeout_s):
            attempts.append(cmd)
            return ExecResult(1, "", "нет файлов")

    service = TaskService(Fake(), tmp_path / "data")
    task = service.run("создать файл", max_steps=4, max_verify_attempts=2,
                       executor_factory=Executor, use_memory=False)
    assert service.store.task(task)["status"] == "budget_steps"
    assert attempts == []


@pytest.mark.security
def test_error_event_does_not_store_exception_text(tmp_path):
    class Fake:
        cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}}})

        def chat(self, role, messages, **kwargs):
            raise RuntimeError("SECRET_TOKEN_from_model")

    service = TaskService(Fake(), tmp_path / "data")
    task = service.run("задача", max_steps=1, use_memory=False)
    assert service.store.task(task)["status"] == "error"
    assert "SECRET_TOKEN_from_model" not in str(service.store.events(task))


def test_resume_cannot_repeat_action_with_unknown_outcome(tmp_path):
    class NeverCalled:
        cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}}})

        def chat(self, *_args, **_kwargs):
            pytest.fail("Неизвестное действие нельзя автоматически повторять")

    service = TaskService(NeverCalled(), tmp_path)
    task = service.store.create("исходная задача")
    service.store.transition(task, "running")
    action = service.store.begin_action(task, {"stage": "tool", "tool": "run_command"})
    service.store.interrupt(task, expected={"running"})
    with pytest.raises(ValueError, match="неизвестного исхода"):
        service.run(resume=task)
    with service.store.connection() as db:
        assert db.execute("SELECT status FROM actions WHERE id=?", (action,)).fetchone()[0] == "unknown"


def test_resume_cannot_repeat_unfinished_action_before_recovery(tmp_path):
    class NeverCalled:
        cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}}})
    service = TaskService(NeverCalled(), tmp_path)
    task = service.store.create("работа до аварии")
    service.store.transition(task, "running")
    service.store.begin_action(task, {"stage": "tool", "tool": "write_file"})
    with pytest.raises(ValueError, match="неизвестного исхода"):
        service.run(resume=task)


def test_compact_history_preserves_prefix_and_latest_tool():
    messages = [
        {"role": "system", "content": "правила"},
        {"role": "user", "content": "задача"},
        {"role": "assistant", "tool_calls": [{"function": {"name": "write_file", "arguments": {"content": "x" * 1000}}}]},
        {"role": "tool", "content": "старый" * 500},
        {"role": "tool", "content": "последний результат"},
    ]
    result = compact_history(messages, 100)
    assert result[:2] == messages[:2]
    assert result[-1] == messages[-1]
    assert result[3]["content"] == "[старый результат инструмента скрыт]"
    assert result[2]["tool_calls"][0]["function"]["arguments"]["content"] != "x" * 1000


def test_resume_keeps_history_and_step_numbers(tmp_path):
    script = iter([
        {"role": "assistant", "content": "план"},
        {"role": "assistant", "content": "", "tool_calls": [{"function": {
            "name": "write_file", "arguments": {"path": "a.txt", "content": "готово"}}}]},
        {"role": "assistant", "content": "", "tool_calls": [{"function": {
            "name": "finish", "arguments": {"summary": "готово", "success": True}}}]},
    ])
    histories = []

    class Fake:
        cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}}})

        def chat(self, role, messages, **kwargs):
            histories.append(list(messages))
            msg = next(script)
            return ChatResult(role, "fake", msg["content"], raw={"message": msg})

    class Executor:
        def __init__(self, ws):
            pass

        def run(self, cmd, timeout_s):
            return ExecResult(0, "", "")

    service = TaskService(Fake(), tmp_path / "data")
    task = service.run("задача", max_steps=1, executor_factory=Executor)
    resumed = service.run(resume=task, max_steps=1, verify="true", executor_factory=Executor)
    assert resumed == task
    assert any(m.get("tool_name") == "write_file" for m in histories[-1])
    with service.store.connection() as db:
        actions = [row[0] for row in db.execute("SELECT payload FROM actions WHERE task_id=?", (task,))]
    assert any('"step": 1' in action for action in actions)


def test_ask_always_denial_is_returned_to_model(tmp_path):
    script = iter([
        {"role": "assistant", "content": "план"},
        {"role": "assistant", "content": "", "tool_calls": [{"function": {
            "name": "write_file", "arguments": {"path": "a.txt", "content": "x"}}}]},
    ])

    class Fake:
        cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}}})

        def chat(self, role, messages, **kwargs):
            msg = next(script)
            return ChatResult(role, "fake", msg["content"], raw={"message": msg})

    service = TaskService(Fake(), tmp_path / "data")
    task = service.run("задача", max_steps=1, autonomy="ask-always", confirm=lambda n, a: False)
    assert not (service.root / "projects" / task / "a.txt").exists()
    _, history = service.store.load_checkpoint(task)
    assert "отклонено" in history[-1]["content"]


def test_episodic_summary_is_saved_and_indexed(tmp_path):
    class Fake:
        cfg = Config.model_validate({"roles": {"coder": {"model": "coder"},
                                               "small": {"model": "small"}}})

        def chat(self, role, messages, **kwargs):
            return ChatResult(role, role, "создан файл" if role == "small" else "план")

        def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    service = TaskService(Fake(), tmp_path / "data")
    task = service.run("задача", max_steps=0)
    with service.store.connection() as db:
        assert db.execute("SELECT text FROM summaries WHERE task_id=?", (task,)).fetchone()[0] == "создан файл"
    from agentos.memory import VectorIndex
    assert VectorIndex(service.store.path, service.router).search("файл")[0]["path"] == f"episodes/{task}.md"


def test_memory_can_be_disabled_for_ab_eval(tmp_path):
    class Fake:
        cfg = Config.model_validate({"roles": {"coder": {"model": "coder"},
                                               "small": {"model": "small"}}})

        def chat(self, role, messages, **kwargs):
            assert role == "coder"
            return ChatResult(role, role, "план")

        def embed(self, texts):
            raise AssertionError("Эмбеддинг не должен вызываться")

    service = TaskService(Fake(), tmp_path / "data")
    task = service.run("задача", max_steps=0, use_memory=False)
    with service.store.connection() as db:
        assert db.execute("SELECT 1 FROM summaries WHERE task_id=?", (task,)).fetchone() is None


def test_find_tool_exposes_only_selected_generated_schema(tmp_path):
    directory = tmp_path / "tools" / "generated" / "sample_tool"
    (directory / "tests").mkdir(parents=True)
    (directory / "main.py").write_text("print('{}')")
    from agentos.forge import tool_digest

    # T19.12: в модель попадает только проверенный инструмент с внятным описанием.
    (directory / "manifest.yaml").write_text(
        "name: sample_tool\nversion: 0.1.0\ndescription: parser of log files\n"
        "input_schema: {type: object}\noutput_schema: {type: object}\n"
        f"verified_sha256: {tool_digest(directory)}\nverified_version: 0.1.0\n")
    script = iter([
        {"role": "assistant", "content": "план"},
        {"role": "assistant", "content": "", "tool_calls": [{"function": {
            "name": "find_tool", "arguments": {"query": "parser"}}}]},
        {"role": "assistant", "content": "", "tool_calls": [{"function": {
            "name": "finish", "arguments": {"summary": "невозможно", "success": False}}}]},
    ])

    class Fake:
        def __init__(self):
            self.cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}}, "root": tmp_path})
            self.seen = []

        def role(self, name):
            return self.cfg.roles[name]

        def chat(self, role, messages, **kwargs):
            self.seen.append(kwargs.get("tools", []))
            msg = next(script)
            return ChatResult(role, "fake", msg["content"], raw={"message": msg})

        def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    fake = Fake()
    service = TaskService(fake, tmp_path / "data")
    service.run("найди парсер", max_steps=2, use_memory=False)
    names = [spec["function"]["name"] for spec in fake.seen[-1]]
    assert "sample_tool" in names


def test_openscad_recovers_text_write_before_native_finish(tmp_path):
    from agentos.scene_pipeline import OPENSCAD_STACK

    source = "cube(12);\n"
    message = {
        "role": "assistant",
        "content": ("<function=write_file>\n<parameter=path>\nmodel.scad\n</parameter>\n"
                    f"<parameter=content>\n{source}</parameter>\n</function>\n</tool_call>"),
        "tool_calls": [{"function": {"name": "finish", "arguments": {"summary": "Готово", "success": True}}}],
    }

    class Fake:
        cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}}})

        def chat(self, role, *args, **kwargs):
            return ChatResult(role, "fake", message["content"], raw={"message": message})

    class Recorder(LocalExecutor):
        def run(self, command, timeout_s):
            assert command == "openscad -o _renders/model.stl model.scad"
            assert self.ws.resolve("model.scad").read_text() == source
            return ExecResult(0, "", "")

    service = TaskService(Fake(), tmp_path / "data")
    task = service.run("Куб", stack=OPENSCAD_STACK, executor_factory=Recorder,
                       verify="openscad -o _renders/model.stl model.scad", confirm=lambda *_: True)
    assert service.store.task(task)["status"] == "done"


def test_openscad_text_write_refuses_another_path():
    from agentos.engine import _recover_scene_write

    content = ("<function=write_file>\n<parameter=path>\n../model.scad\n</parameter>\n"
               "<parameter=content>\ncube(12);\n</parameter>\n</function>\n</tool_call>")
    message = {"content": content}
    assert not _recover_scene_write(message, "model.scad")
    assert message == {"content": content}


def test_recover_blender_write_with_prose_prefix():
    from agentos.engine import _recover_scene_write

    source = "import bpy\n"
    content = ("Создам сценарий.\n\n<function=write_file>\n<parameter=path>\nmodel.py\n</parameter>\n"
               f"<parameter=content>\n{source}</parameter>\n</function>\n</tool_call>")
    message = {"content": content}
    assert _recover_scene_write(message, "model.py")
    assert message["tool_calls"] == [
        {"function": {"name": "write_file", "arguments": {"path": "model.py", "content": source}}},
    ]
    for invalid in (content.replace("model.py", "other.py"), content.removesuffix("</tool_call>")):
        assert not _recover_scene_write({"content": invalid}, "model.py")
