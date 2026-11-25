"""Контракт инструментов и реестр.

Инструмент = имя + описание + pydantic-модель параметров + функция. Реестр сам проверяет
аргументы, превращает любые ошибки в понятный текст для модели (она должна уметь исправиться)
и обрезает слишком длинный вывод, чтобы не забивать контекстное окно.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError


class ToolError(Exception):
    """Ожидаемая ошибка инструмента. Её текст увидит модель, пишите его так, чтобы по нему можно было исправиться."""


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    output: str


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    params: type[BaseModel]
    func: Callable[[Any], str]
    risky: bool = False   # требует подтверждения на уровне автономности ask-risky


ERROR_LINE = re.compile(r"error|fail|exception|traceback|assert|panic|fatal|\bCS\d{4}\b|^E\s{2,}|^FAILED\b|"
                        r"ошибк|не пройден", re.IGNORECASE)


def truncate(text: str, limit: int, *, smart: bool = True) -> str:
    """Начало + конец + сводка: строки ошибок из вырезанной середины сохраняются (T19.3).

    smart=False — прежняя схема (60% начала и 40% конца) для замеров «до».
    """
    if len(text) <= limit:
        return text
    if not smart:
        head = int(limit * 0.6)
        tail = limit - head
        cut = len(text) - head - tail
        return f"{text[:head]}\n… [обрезано {cut} символов] …\n{text[-tail:]}"
    head, tail = int(limit * 0.4), int(limit * 0.4)
    middle = text[head:len(text) - tail]
    budget = limit - head - tail
    errors, used = [], 0
    for line in dict.fromkeys(line.strip() for line in middle.splitlines() if ERROR_LINE.search(line)):
        if used + len(line) + 1 > budget - 120:
            break
        errors.append(line[:400])
        used += len(errors[-1]) + 1
    lines_cut = middle.count("\n")
    summary = f"\n… [вырезано {len(middle)} символов, {lines_cut} строк"
    summary += (f"; строки ошибок из вырезанного ({len(errors)}):]\n" + "\n".join(errors) + "\n…\n"
                if errors else "; строк ошибок там нет] …\n")
    return text[:head] + summary + text[len(text) - tail:]


def _clean_schema(node: Any) -> Any:
    """Убирает служебные 'title' из JSON-схемы: малым моделям лишние токены вредят."""
    if isinstance(node, dict):
        return {k: _clean_schema(v) for k, v in node.items() if not (k == "title" and isinstance(v, str))}
    if isinstance(node, list):
        return [_clean_schema(v) for v in node]
    return node


class ToolRegistry:
    def __init__(self, max_output_chars: int = 8000, smart_truncate: bool = True):
        self._tools: dict[str, Tool] = {}
        self.max_output_chars = max_output_chars
        self.smart_truncate = smart_truncate
        # T19.3: кэш чтений (путь → отпечаток), сбрасывается при записи, командах и сжатии истории.
        self.read_cache: dict | None = {}

    def invalidate_reads(self) -> None:
        if self.read_cache is not None:
            self.read_cache.clear()

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"Инструмент '{tool.name}' уже зарегистрирован")
        self._tools[tool.name] = tool

    def names(self) -> list[str]:
        return sorted(self._tools)

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def describe(self) -> list[tuple[str, str, bool]]:
        return [(t.name, t.description, t.risky) for t in sorted(self._tools.values(), key=lambda t: t.name)]

    def ollama_specs(self, only: list[str] | None = None) -> list[dict]:
        """Описание инструментов в формате `tools` для Ollama/OpenAI."""
        out = []
        for t in sorted(self._tools.values(), key=lambda t: t.name):
            if only is not None and t.name not in only:
                continue
            out.append({
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": _clean_schema(t.params.model_json_schema()),
                },
            })
        return out

    def call(self, name: str, args: dict | str | None) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(False, f"Неизвестный инструмент '{name}'. Доступны: {', '.join(self.names())}")
        if isinstance(args, str):  # часть моделей присылает аргументы строкой JSON
            try:
                args = json.loads(args) if args.strip() else {}
            except json.JSONDecodeError as e:
                return ToolResult(False, f"Аргументы не являются корректным JSON: {e}")
        try:
            params = tool.params.model_validate(args or {})
        except ValidationError as e:
            problems = "; ".join(
                f"{'.'.join(str(x) for x in err['loc']) or 'аргументы'}: {err['msg']}" for err in e.errors()
            )
            return ToolResult(False, f"Неверные аргументы инструмента '{name}': {problems}")
        try:
            out = tool.func(params)
        except ToolError as e:
            return ToolResult(False, str(e))
        except Exception as e:  # noqa: BLE001 - инструмент не должен ронять весь цикл агента
            return ToolResult(False, f"Внутренняя ошибка инструмента '{name}': {type(e).__name__}")
        if name not in {"read_file", "list_dir", "search", "repo_map", "find_code"}:
            # Запись, правка и команды могут менять файлы: прежние чтения больше не актуальны.
            self.invalidate_reads()
        return ToolResult(True, truncate(out, self.max_output_chars, smart=self.smart_truncate))
