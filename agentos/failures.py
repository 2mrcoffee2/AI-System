"""Грубая классификация причин неуспешного запуска по записанным событиям."""

from __future__ import annotations

import json


def classify_failure(status: str, events: list[dict]) -> str:
    """Вернуть одну категорию из таксономии, не читая содержимое файлов."""
    if status in {"budget_time", "paused"}:
        return "resources"
    if status == "context_exhausted":
        return "context"
    if status == "verify_failed":
        return "verification"
    for event in reversed(events):
        payload = event.get("payload", {})
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError:
                payload = {}
        if event.get("component") == "resources":
            return "resources"
        if event.get("component") == "error":
            kind = payload.get("type", "")
            if kind in {"ContextOverflow"}:
                return "context"
            if kind in {"JSONDecodeError", "ValidationError"}:
                return "call_format"
            if kind in {"ToolError", "OSError", "FileNotFoundError"}:
                return "environment"
    if status in {"stuck", "gave_up"}:
        return "logic"
    return "environment" if status == "error" else "logic"
