"""T19.3: экономия контекста — усечение с ошибками, кэш чтений, стабильный префикс, токены на задачу."""

import io
import json
from contextlib import redirect_stdout

import pytest

from agentos.core.perf import context_benchmark
from agentos.core.state import Store
from agentos.tools import ToolRegistry, Workspace
from agentos.tools.base import truncate
from agentos.tools.fs import register_fs_tools


def long_output(error_lines):
    noise = [f"tests/test_x.py::test_{index} PASSED" for index in range(800)]
    return "\n".join(noise[:400] + error_lines + noise[400:])


def test_truncated_output_keeps_error_lines_from_middle():
    errors = ["E       AssertionError: assert 2 == 3", "FAILED tests/test_x.py::test_sum - assert 2 == 3",
              "src/app.cs(12,5): error CS0103: The name 'x' does not exist", "Traceback (most recent call last):"]
    text = long_output(errors)
    out = truncate(text, 8000)
    assert len(out) <= 8000 + 200
    for line in errors:
        assert line in out, line
    assert text[:3000] in out and text[-3000:] in out
    assert "строки ошибок из вырезанного (4)" in out


def test_old_scheme_kept_for_measurements_and_no_errors_case():
    text = long_output(["E   AssertionError: boom"])
    assert "AssertionError" not in truncate(text, 8000, smart=False)
    quiet = truncate(long_output([]), 8000)
    assert "строк ошибок там нет" in quiet
    assert truncate("коротко", 100) == "коротко"


def registry(tmp_path):
    ws = Workspace(tmp_path)
    (tmp_path / "app.py").write_text("x = 1\n" * 50, encoding="utf-8")
    reg = ToolRegistry()
    register_fs_tools(reg, ws)
    return reg


def test_repeated_read_of_unchanged_file_is_short(tmp_path):
    reg = registry(tmp_path)
    first = reg.call("read_file", {"path": "app.py"}).output
    second = reg.call("read_file", {"path": "app.py"}).output
    assert "x = 1" in first and "без изменений с прошлого чтения" in second and "x = 1" not in second
    assert "x = 1" in reg.call("read_file", {"path": "app.py", "offset": 10}).output  # другой фрагмент
    listing = reg.call("list_dir", {"path": "."}).output
    assert "app.py" in listing and "не менялась" in reg.call("list_dir", {"path": "."}).output


def test_read_cache_invalidated_by_write_change_and_disabled(tmp_path):
    reg = registry(tmp_path)
    reg.call("read_file", {"path": "app.py"})
    reg.call("edit_file", {"path": "app.py", "old": "x = 1\n" * 50, "new": "y = 2\n"})
    assert "y = 2" in reg.call("read_file", {"path": "app.py"}).output
    (tmp_path / "app.py").write_text("z = 3\n", encoding="utf-8")  # изменение снаружи (команда)
    assert "z = 3" in reg.call("read_file", {"path": "app.py"}).output
    reg.invalidate_reads()
    assert "z = 3" in reg.call("read_file", {"path": "app.py"}).output
    off = registry(tmp_path / "off")
    off.read_cache = None
    assert "x = 1" in off.call("read_file", {"path": "app.py"}).output
    assert "x = 1" in off.call("read_file", {"path": "app.py"}).output


def benchmark(tmp_path, enabled):
    with redirect_stdout(io.StringIO()):
        return context_benchmark(tmp_path, read_cache=enabled, smart_truncate=enabled, edit_hint=enabled)


@pytest.mark.slow
def test_tokens_per_task_drop_on_fixed_scenario(tmp_path):
    before = benchmark(tmp_path / "before", False)
    after = benchmark(tmp_path / "after", True)
    assert before["status"] == after["status"] == "done"
    assert before["model_calls"] == after["model_calls"]
    assert after["prompt_tokens"] < before["prompt_tokens"] * 0.85
    assert after["error_line_visible"] and not before["error_line_visible"]


@pytest.mark.slow
def test_system_prefix_is_stable_between_tasks(tmp_path):
    # Системное сообщение не зависит от задачи и времени: у двух прогонов оно совпадает байт в байт,
    # поэтому Ollama переиспользует кэш префикса.
    systems = []
    for name in ("one", "two"):
        benchmark(tmp_path / name, True)
        store = Store(tmp_path / name / "data" / "state.sqlite")
        with store.connection() as db:
            row = db.execute("SELECT messages FROM checkpoints").fetchone()
        systems.append(json.loads(row["messages"])[0]["content"])
    assert systems[0] == systems[1] and "edit_file" in systems[0]
