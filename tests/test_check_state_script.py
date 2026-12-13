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


def test_the_root_roadmap_is_the_only_plan():
    """P6 удалил docs/ROADMAP.md: план один, и скрипт читает именно его."""
    assert not (ROOT / "docs" / "ROADMAP.md").exists()
    assert not (ROOT / "AgentOS_Roadmap.md").exists()
    source = SCRIPT.read_text(encoding="utf-8")
    assert 'ROOT / "ROADMAP.md"' in source
    assert '"docs" / "ROADMAP.md"' not in source


def test_repository_state_matches_the_canonical_roadmap():
    module = load()
    assert module.check_state(ROOT / "ROADMAP.md", ROOT / "docs" / "STATE.md",
                              ROOT / "docs" / "3D_FROZEN.md") == []


def test_frozen_3d_tasks_are_still_required_in_state():
    """Задачи вынесенного S9 остаются в сверке: без 3D_FROZEN.md строки T9 лишние."""
    module = load()
    problems = module.check_state(ROOT / "ROADMAP.md", ROOT / "docs" / "STATE.md")
    assert problems and all(p.startswith("Лишняя строка T9.") for p in problems)


def test_live_acceptance_table_is_required_and_checked(tmp_path):
    """Таблица живой приёмки обязательна, «нет: причина» остаётся отрицательным статусом."""
    module = load()
    roadmap = tmp_path / "ROADMAP.md"
    state = tmp_path / "STATE.md"
    roadmap.write_text("**T0.1** задача\n", encoding="utf-8")
    state.write_text("| T0.1 | да | tests/test_x.py | 2026-12-02 |\n", encoding="utf-8")
    assert module.check_state(roadmap, state) == [
        "Нет таблицы живой приёмки ключевых сценариев (строки L1, L2, …)"]
    state.write_text("| T0.1 | да | tests/test_x.py | 2026-12-02 |\n"
                     "| L1 | да | нет | нет: модели не запускались |\n", encoding="utf-8")
    assert module.check_state(roadmap, state) == []
    state.write_text("| T0.1 | да | tests/test_x.py | 2026-12-02 |\n"
                     "| L1 | да | нет | да, запускали |\n", encoding="utf-8")
    assert module.check_state(roadmap, state) == ["У L1 нет даты живой проверки"]


def test_script_reports_a_missing_row_and_exits_nonzero(tmp_path):
    module = load()
    roadmap = tmp_path / "ROADMAP.md"
    state = tmp_path / "STATE.md"
    live = "| L1 | да | нет | нет |\n"  # таблица живой приёмки обязательна, см. тест выше
    roadmap.write_text("**T0.1** задача\n**T0.2** вторая\n", encoding="utf-8")
    state.write_text("| T0.1 | да | tests/test_x.py | 2026-12-02 |\n" + live, encoding="utf-8")
    assert module.check_state(roadmap, state) == ["Нет строки для T0.2"]
    state.write_text("| T0.1 | да | нет | нет |\n| T0.2 | да | нет | нет |\n| T0.3 | да | нет | нет |\n"
                     + live, encoding="utf-8")
    assert module.check_state(roadmap, state) == ["Лишняя строка T0.3"]


def test_script_run_on_the_repository_exits_zero():
    result = subprocess.run([sys.executable, str(SCRIPT)], cwd=ROOT, capture_output=True,
                            text=True, check=False)
    assert result.returncode == 0, result.stderr
