"""План шагов оркестратора и проверка зависимостей."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from ..core.context import ContextBuilder
from .orchestrator import Spec


class PlanStep(BaseModel):
    id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    depends_on: list[str] = Field(default_factory=list)
    files: list[str] = Field(default_factory=list)
    verify_cmd: str = Field(min_length=1)
    complexity: Literal["routine", "ordinary", "complex"] = "ordinary"


class Plan(BaseModel):
    steps: list[PlanStep] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_graph(self):
        ids = [step.id for step in self.steps]
        if len(ids) != len(set(ids)):
            raise ValueError("Повторяющиеся id шагов")
        graph = {step.id: step.depends_on for step in self.steps}
        visited: set[str] = set()
        active: set[str] = set()

        def visit(node: str) -> None:
            if node in active:
                raise ValueError("Цикл зависимостей плана")
            if node in visited:
                return
            active.add(node)
            for dependency in graph[node]:
                if dependency not in graph:
                    raise ValueError(f"Неизвестная зависимость: {dependency}")
                visit(dependency)
            active.remove(node)
            visited.add(node)

        for step_id in ids:
            visit(step_id)
        return self


def build_plan(spec: Spec, router, repo_map: str, recipes: str = "", *, role="heavy") -> Plan:
    """Запросить план у heavy с картой репозитория и проверить его граф."""
    context = ContextBuilder(max(256, router.role(role).num_ctx // 2)).build(
        spec=spec.model_dump_json(), repo_map=repo_map, recipes=recipes)
    messages = [{"role": "system", "content": "Разбей проект на модули и небольшие проверяемые шаги с зависимостями. Каждый шаг меняет один файл или функцию; дифф шага должен быть небольшим. Верни JSON."},
                {"role": "user", "content": context}]
    return router.chat(role, messages, schema=Plan, think=True if role == "heavy" else None).parsed
