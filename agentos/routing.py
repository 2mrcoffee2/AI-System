"""Маршрутизация русских запросов к подходящему конвейеру."""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, Field


TaskKind = Literal["code", "3d", "comms", "research", "files", "other"]


class RouteDecision(BaseModel):
    kind: TaskKind
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str = ""


def classify_request(router, request: str, *, threshold: float = 0.7,
                     ask: Callable[[str], TaskKind | None] | None = None) -> RouteDecision:
    """При низкой уверенности спросить человека, иначе вернуть выбор модели."""
    if not request.strip():
        raise ValueError("Пустой запрос")
    if not 0 <= threshold <= 1:
        raise ValueError("Порог уверенности должен быть от 0 до 1")
    role = "small" if "small" in router.cfg.roles else "fast"
    messages = [{"role": "system", "content":
                 "Классифицируй задачу в code, 3d, comms, research, files или other. "
                 "Верни JSON по схеме и оцени уверенность."},
                {"role": "user", "content": request}]
    decision = RouteDecision.model_validate(router.chat(role, messages,
                                                        schema=RouteDecision, think=False).parsed)
    if decision.confidence < threshold or decision.kind == "other":
        if ask is None:
            return RouteDecision(kind="other", confidence=decision.confidence,
                                 reason="Уточните тип задачи: код, 3D, сообщения, исследование или файлы")
        selected = ask("Какой тип задачи нужен: code, 3d, comms, research или files?")
        if selected not in {"code", "3d", "comms", "research", "files"}:
            return RouteDecision(kind="other", confidence=decision.confidence,
                                 reason="Тип задачи не уточнён")
        return RouteDecision(kind=selected, confidence=1.0, reason="Выбор человека")
    return decision
