"""F4.2: скрипт сверки команд документации с `agentos --help` (docs/ROADMAP.md T14.1)."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts" / "check_cli_docs.py"


def load():
    spec = importlib.util.spec_from_file_location("check_cli_docs_script", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_documented_commands_ignores_cross_line_match():
    module = load()
    text = "команда agentos\nagentos stats что-то"
    assert module.documented_commands(text) == {"stats"}


def test_documented_commands_picks_subcommand():
    module = load()
    text = "запустите `agentos panel` или `agentos doctor`."
    assert module.documented_commands(text) == {"panel", "doctor"}


def test_check_reports_unknown_command(tmp_path):
    module = load()
    doc = tmp_path / "guide.md"
    doc.write_text("смотрите `agentos frobnicate --now`", encoding="utf-8")
    problems = module.check([doc], {"panel", "doctor"})
    assert problems == {doc: {"frobnicate"}}


def test_check_passes_when_all_known(tmp_path):
    module = load()
    doc = tmp_path / "guide.md"
    doc.write_text("смотрите `agentos panel`", encoding="utf-8")
    assert module.check([doc], {"panel"}) == {}


def test_project_markdown_has_no_unknown_commands():
    module = load()
    commands = module.known_commands()
    doc_paths = {path for pattern in module.DOC_GLOBS for path in module.ROOT.glob(pattern)
                 if path.name not in module.EXCLUDE_DOCS}
    problems = module.check(sorted(doc_paths), commands)
    assert problems == {}, problems
