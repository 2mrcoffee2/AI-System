"""Фактический отчёт по файлам через изолированные читатели Tool-Forge."""

from __future__ import annotations

import csv
from io import StringIO
from pathlib import Path

from .forge import run_generated_tool
from .tools import Workspace
from .tools.base import ToolError

READERS = {".csv": "csv_reader", ".xlsx": "xlsx_reader", ".pdf": "pdf_reader",
           ".docx": "docx_reader", ".zip": "archive_reader", ".tar": "archive_reader",
           ".tgz": "archive_reader", ".7z": "archive_reader"}


def _number(value) -> float | None:
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _csv_facts(rows: list[dict], source: str) -> list[str]:
    facts = [f"| `{source}` | Строк данных | {len(rows)} | строка 2–{len(rows)+1} |"]
    for column in rows[0] if rows else []:
        values = [_number(row.get(column)) for row in rows]
        if values and all(value is not None for value in values):
            facts.append(f"| `{source}` | Сумма «{column}» | {sum(values):g} | столбец {column} |")
    return facts


def analyze_files(workspace: str | Path, tools_root: str | Path, sandbox_cfg) -> Path:
    """Читать файлы в Docker и записать ссылки на конкретные источники."""
    ws = Workspace(workspace)
    tool_dir = Path(tools_root)
    table: list[str] = []
    notes: list[str] = []
    inspected = 0
    for file in sorted(ws.root.rglob("*")):
        if not file.is_file() or file.is_symlink() or file.name == "REPORT.md":
            continue
        relative = file.relative_to(ws.root).as_posix()
        try:
            ws.resolve(relative)
        except ToolError:
            continue
        suffix = file.suffix.lower()
        if suffix in READERS:
            result = run_generated_tool(tool_dir / READERS[suffix], ws,
                                        sandbox_cfg, {"path": relative})
            inspected += 1
            if suffix == ".csv":
                table.extend(_csv_facts(result.get("rows", []), relative))
            elif suffix == ".xlsx":
                for sheet, rows in result.get("sheets", {}).items():
                    data = rows[1:] if rows else []
                    source = relative + "#" + sheet
                    table.append(f"| `{source}` | Строк данных | {len(data)} | лист {sheet} |")
                    for index, heading in enumerate(rows[0] if rows else []):
                        numbers = [_number(row[index]) for row in data if len(row) > index]
                        if numbers and len(numbers) == len(data) and all(n is not None for n in numbers):
                            table.append(f"| `{source}` | Сумма «{heading}» | {sum(numbers):g} | лист {sheet}, столбец {heading} |")
            elif suffix == ".pdf":
                pages = result.get("pages", [])
                table.append(f"| `{relative}` | Страниц | {len(pages)} | страницы 1–{len(pages)} |")
                notes.extend(f"- `{relative}`, страница {index}: {text[:180].strip()}"
                             for index, text in enumerate(pages, 1) if text.strip())
            elif suffix == ".docx":
                paragraphs = result.get("paragraphs", [])
                table.append(f"| `{relative}` | Абзацев | {len(paragraphs)} | абзацы 1–{len(paragraphs)} |")
                notes.extend(f"- `{relative}`, абзац {index}: {text[:180]}"
                             for index, text in enumerate(paragraphs, 1))
            else:
                entries = result.get("entries", [])
                table.append(f"| `{relative}` | Файлов в архиве | {len(entries)} | архив |")
                for entry in entries:
                    if entry["path"].lower().endswith(".csv"):
                        rows = list(csv.DictReader(StringIO(entry["text"])))
                        table.extend(_csv_facts(rows, relative + "!" + entry["path"]))
        elif suffix in {".log", ".txt"} and file.stat().st_size <= 1_000_000:
            content = file.read_text(encoding="utf-8", errors="replace")
            lines = content.splitlines()
            inspected += 1
            table.append(f"| `{relative}` | Строк | {len(lines)} | строки 1–{len(lines)} |")
            notes.extend(f"- `{relative}`, строка {index}: {line[:180]}"
                         for index, line in enumerate(lines, 1)
                         if "error" in line.casefold() or "ошибка" in line.casefold())
    report = ws.resolve("REPORT.md", writable=True)
    report.write_text("# Анализ файлов\n\n"
                      + f"Изучено файлов: {inspected}.\n\n"
                      + "| Источник | Показатель | Значение | Где проверить |\n"
                      + "|---|---|---:|---|\n"
                      + ("\n".join(table) or "| — | Данных нет | — | — |")
                      + "\n\n## Выдержки и ошибки\n\n"
                      + ("\n".join(notes[:100]) or "Не обнаружены.") + "\n",
                      encoding="utf-8", newline="\n")
    return report
