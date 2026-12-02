"""Сверить таблицу статусов docs/STATE.md с задачами S0–S10 из ROADMAP.md."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TASK = re.compile(r"^\*\*(T(?:10|[0-9])\.\d+)\b", re.MULTILINE)
ROW = re.compile(r"^\|\s*(T(?:10|[0-9])\.\d+)\s*\|([^\n]+)$", re.MULTILINE)


def check_state(roadmap: Path, state: Path) -> list[str]:
    expected = TASK.findall(roadmap.read_text(encoding="utf-8"))
    rows = ROW.findall(state.read_text(encoding="utf-8"))
    actual = [identifier for identifier, _ in rows]
    problems = []
    for identifier in sorted(set(expected) - set(actual)):
        problems.append(f"Нет строки для {identifier}")
    for identifier in sorted(set(actual) - set(expected)):
        problems.append(f"Лишняя строка {identifier}")
    for identifier in sorted({item for item in actual if actual.count(item) > 1}):
        problems.append(f"Повторяется {identifier}")
    for identifier, content in rows:
        cells = [cell.strip() for cell in content.split("|")]
        if len(cells) != 4 or cells[-1] != "":
            problems.append(f"У {identifier} нужны три статуса")
            continue
        implemented, tested, live = cells[:3]
        if not all((implemented, tested, live)):
            problems.append(f"Пустой статус у {identifier}")
        if tested != "нет" and "tests/" not in tested:
            problems.append(f"У {identifier} нет ссылки на тест")
        if live != "нет" and not re.search(r"\d{4}-\d{2}-\d{2}", live):
            problems.append(f"У {identifier} нет даты живой проверки")
    return problems


if __name__ == "__main__":
    # Канонический роадмап — ROADMAP.md в корне; docs/ROADMAP.md — строка-ссылка на него.
    errors = check_state(ROOT / "ROADMAP.md", ROOT / "docs" / "STATE.md")
    for error in errors:
        print(error, file=sys.stderr)
    raise SystemExit(1 if errors else 0)
