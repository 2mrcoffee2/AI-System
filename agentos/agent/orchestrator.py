"""Структурирование задачи и проверка плана оркестратора."""

from __future__ import annotations

from collections.abc import Callable

from pydantic import BaseModel, Field


class Spec(BaseModel):
    goal: str = Field(min_length=1)
    acceptance_criteria: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    stack: str = "python"
    assumptions: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)


def intake(prompt: str, router, *, no_ask: bool = False,
           ask: Callable[[str], str] | None = None) -> Spec:
    """Получить спецификацию через роль small/fast и обработать до пяти вопросов."""
    role = "small" if "small" in router.cfg.roles else "fast"
    messages = [{"role": "system", "content": "Преобразуй запрос в точную спецификацию проекта. Верни JSON по схеме."},
                {"role": "user", "content": prompt}]
    spec = router.chat(role, messages, schema=Spec).parsed
    questions = spec.open_questions[:5]
    if no_ask or ask is None:
        spec.assumptions.extend(f"Неуточнённый вопрос: {question}" for question in questions)
    else:
        spec.assumptions.extend(f"{question} Ответ: {ask(question)}" for question in questions)
    spec.open_questions = []
    return spec


