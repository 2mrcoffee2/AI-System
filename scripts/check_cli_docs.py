#!/usr/bin/env python3
"""T14.1: все команды `agentos ...`, упомянутые в документации, существуют в `agentos --help`.

Не трогает Ollama/Docker: `--help` строит только argparse-парсер. Печатает расхождения
и возвращает ненулевой код, если в документации упомянута неизвестная подкоманда.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOC_GLOBS = ["docs/*.md", "*.md"]
# Планы, аудиты и история — там законно упоминаются ещё не сделанные команды (ROADMAP и т.п.).
# Разделение совпадает с картой в CLAUDE.md: «готово сейчас» против «план»/«аудит»/«решения».
EXCLUDE_DOCS = {
    "ROADMAP.md", "STATE.md", "KNOWN_ISSUES.md", "DECISIONS.md", "HANDOFF.md",
    "SYSTEM_AUDIT.md", "QUALITY_AUDIT.md", "BASELINE.md", "PERF_BASELINE.md", "PERF.md",
    "CI_DIAGNOSIS.md", "PANEL_QUEUE_AUDIT.md", "VERIFY_S11.md", "FAILURE_TAXONOMY.md",
    "SMOKE.md", "PLAN.md",
}
COMMAND_RX = re.compile(r"`?\bagentos[ \t]+([a-z][a-z0-9_-]*)")
NOT_COMMANDS: set[str] = set()  # зарезервировано для будущих исключений


def known_commands(run=subprocess.run) -> set[str]:
    result = run([sys.executable, "-m", "agentos.cli", "--help"], capture_output=True, text=True,
                 timeout=30, check=False, cwd=ROOT)
    match = re.search(r"\{([a-z0-9,_-]+)\}", result.stdout)
    if not match:
        raise RuntimeError("Не удалось прочитать список команд из `agentos --help`:\n" + result.stdout)
    return set(match.group(1).split(","))


def documented_commands(doc_text: str) -> set[str]:
    return {m.group(1) for m in COMMAND_RX.finditer(doc_text)} - NOT_COMMANDS


def check(doc_paths: list[Path], commands: set[str]) -> dict[Path, set[str]]:
    """Путь документа -> команды, упомянутые в нём, но не найденные в `agentos --help`."""
    problems = {}
    for path in doc_paths:
        text = path.read_text(encoding="utf-8")
        unknown = documented_commands(text) - commands
        if unknown:
            problems[path] = unknown
    return problems


def main() -> int:
    commands = known_commands()
    doc_paths = sorted({path for pattern in DOC_GLOBS for path in ROOT.glob(pattern)
                        if path.name not in EXCLUDE_DOCS})
    problems = check(doc_paths, commands)
    if not problems:
        print(f"Сверка пройдена: все команды документации входят в `agentos --help` ({len(commands)} команд).")
        return 0
    for path, unknown in problems.items():
        print(f"{path.relative_to(ROOT)}: неизвестные команды {sorted(unknown)}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
