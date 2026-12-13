"""Сверить таблицы статусов docs/STATE.md с задачами из плана.

Источники задач: ROADMAP.md в корне (единственный план) и docs/3D_FROZEN.md,
куда вынесен замороженный спринт S9 — его задачи `T9.*` остаются в общей
нумерации и обязаны иметь строку статуса.

Сверяются только задачи с идентификатором вида `**T0.1**`…`**T10.4**`: у них в
STATE.md есть строки с голым идентификатором в первой ячейке. Задачи S11 и
дальше описаны в STATE.md разделами с текстом в первой ячейке и этим скриптом
не сверяются — ограничение известное, а не упущение.

Дополнительно проверяется таблица живой приёмки ключевых сценариев (строки
`| L1 | …`): те же три колонки и то же правило «живьём — только с датой».
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TASK = re.compile(r"^\*\*(T(?:10|[0-9])\.\d+)\b", re.MULTILINE)
ROW = re.compile(r"^\|\s*(T(?:10|[0-9])\.\d+)\s*\|([^\n]+)$", re.MULTILINE)
LIVE_ROW = re.compile(r"^\|\s*(L\d+)\s*\|([^\n]+)$", re.MULTILINE)
# «нет» и «нет: причина» — одинаково отрицательный статус, причина не делает его положительным.
NEGATIVE = re.compile(r"^нет\b")


def _statuses(identifier: str, content: str, problems: list[str]) -> None:
    """Три непустых статуса, ссылка на тест и дата живой проверки."""
    cells = [cell.strip() for cell in content.split("|")]
    if len(cells) != 4 or cells[-1] != "":
        problems.append(f"У {identifier} нужны три статуса")
        return
    implemented, tested, live = cells[:3]
    if not all((implemented, tested, live)):
        problems.append(f"Пустой статус у {identifier}")
    if not NEGATIVE.match(tested) and "tests/" not in tested:
        problems.append(f"У {identifier} нет ссылки на тест")
    if not NEGATIVE.match(live) and not re.search(r"\d{4}-\d{2}-\d{2}", live):
        problems.append(f"У {identifier} нет даты живой проверки")


def check_state(roadmap: Path, state: Path, *extra_sources: Path) -> list[str]:
    expected = []
    for source in (roadmap, *extra_sources):
        if source.is_file():
            expected += TASK.findall(source.read_text(encoding="utf-8"))
    text = state.read_text(encoding="utf-8")
    rows = ROW.findall(text)
    actual = [identifier for identifier, _ in rows]
    problems = []
    for identifier in sorted(set(expected) - set(actual)):
        problems.append(f"Нет строки для {identifier}")
    for identifier in sorted(set(actual) - set(expected)):
        problems.append(f"Лишняя строка {identifier}")
    for identifier in sorted({item for item in actual if actual.count(item) > 1}):
        problems.append(f"Повторяется {identifier}")
    for identifier, content in rows:
        _statuses(identifier, content, problems)

    live_rows = LIVE_ROW.findall(text)
    if not live_rows:
        problems.append("Нет таблицы живой приёмки ключевых сценариев (строки L1, L2, …)")
    for identifier, content in live_rows:
        _statuses(identifier, content, problems)
    return problems


if __name__ == "__main__":
    # Канонический план — ROADMAP.md в корне; 3D вынесено в docs/3D_FROZEN.md.
    errors = check_state(ROOT / "ROADMAP.md", ROOT / "docs" / "STATE.md",
                         ROOT / "docs" / "3D_FROZEN.md")
    for error in errors:
        print(error, file=sys.stderr)
    raise SystemExit(1 if errors else 0)
