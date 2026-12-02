"""Сверка статусов читает канонический ROADMAP.md в корне, а не ссылку в docs/."""

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts" / "check_state.py"


def load():
    spec = importlib.util.spec_from_file_location("check_state_script", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_docs_roadmap_is_only_a_link_and_is_not_the_source():
    """F1 заменил docs/ROADMAP.md ссылкой: сверять по нему нечего."""
    link = (ROOT / "docs" / "ROADMAP.md").read_text(encoding="utf-8")
    assert "ROADMAP.md" in link and len(link.splitlines()) <= 3
    source = SCRIPT.read_text(encoding="utf-8")
    assert 'ROOT / "ROADMAP.md"' in source
    assert '"docs" / "ROADMAP.md"' not in source


def test_repository_state_matches_the_canonical_roadmap():
    module = load()
    assert module.check_state(ROOT / "ROADMAP.md", ROOT / "docs" / "STATE.md") == []


def test_script_reports_a_missing_row_and_exits_nonzero(tmp_path):
    module = load()
    roadmap = tmp_path / "ROADMAP.md"
    state = tmp_path / "STATE.md"
    roadmap.write_text("**T0.1** задача\n**T0.2** вторая\n", encoding="utf-8")
    state.write_text("| T0.1 | да | tests/test_x.py | 2026-12-02 |\n", encoding="utf-8")
    assert module.check_state(roadmap, state) == ["Нет строки для T0.2"]
    state.write_text("| T0.1 | да | нет | нет |\n| T0.2 | да | нет | нет |\n| T0.3 | да | нет | нет |\n",
                     encoding="utf-8")
    assert module.check_state(roadmap, state) == ["Лишняя строка T0.3"]


def test_script_run_on_the_repository_exits_zero():
    result = subprocess.run([sys.executable, str(SCRIPT)], cwd=ROOT, capture_output=True,
                            text=True, check=False)
    assert result.returncode == 0, result.stderr
