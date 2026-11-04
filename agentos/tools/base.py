"""Контракт инструментов и реестр.

Инструмент = имя + описание + pydantic-модель параметров + функция. Реестр сам проверяет
аргументы, превращает любые ошибки в понятный текст для модели (она должна уметь исправиться)
и обрезает слишком длинный вывод, чтобы не забивать контекстное окно.
"""

from __future__ import annotations

import json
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


def truncate(text: str, limit: int) -> str:
    """Оставляет начало и конец (ошибки обычно в конце), середину заменяет пометкой."""
    if len(text) <= limit:
        return text
    head = int(limit * 0.6)
    tail = limit - head
    cut = len(text) - head - tail
    return f"{text[:head]}\n… [обрезано {cut} символов] …\n{text[-tail:]}"


def _clean_schema(node: Any) -> Any:
    """Убирает служебные 'title' из JSON-схемы: малым моделям лишние токены вредят."""
    if isinstance(node, dict):
        return {k: _clean_schema(v) for k, v in node.items() if not (k == "title" and isinstance(v, str))}
    if isinstance(node, list):
        return [_clean_schema(v) for v in node]
    return node


class ToolRegistry:
    def __init__(self, max_output_chars: int = 8000):
        self._tools: dict[str, Tool] = {}
        self.max_output_chars = max_output_chars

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
            return ToolResult(False, f"Внутренняя ошибка инструмента '{name}': {type(e).__name__}: {e}")
        return ToolResult(True, truncate(out, self.max_output_chars))
