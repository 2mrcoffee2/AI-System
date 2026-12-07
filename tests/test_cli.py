from types import SimpleNamespace

from agentos.cli import cmd_run_report
from agentos.core.state import Store


def test_run_report_shows_tokens(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AGENTOS_DATA", str(tmp_path))
    store = Store(tmp_path / "state.sqlite")
    task = store.create("задача")
    with store.connection() as db:
        store._event(db, task, "model_metrics", {
            "role": "fast", "prompt_tokens": 100, "completion_tokens": 20, "eval_s": 2,
        })
    assert cmd_run_report(SimpleNamespace(), SimpleNamespace(id=task)) == 0
    output = capsys.readouterr().out
    assert "fast" in output and "100" in output and "10.0" in output
