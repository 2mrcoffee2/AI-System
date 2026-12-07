"""Лестница попыток для неуспешного шага."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ..core.config import Config
from ..integrations.cloud import CloudBlocked, ask_cloud
from ..projects.project import Project
from .planner import PlanStep


@dataclass(frozen=True)
class EscalationResult:
    status: str
    level: str
    attempts: int
    report: str


def _stronger(role: str, available: set[str]) -> str:
    order = [name for name in ("fast", "coder", "heavy") if name in available]
    if role not in order or not order:
        return role
    return order[min(order.index(role) + 1, len(order) - 1)]


def resolve_failure(step: PlanStep, reason: str, role: str, cfg: Config, project: Project,
                    run_step: Callable[[str, str], str], confirm_cloud: Callable[[str], bool] | None,
                    cloud_call: Callable[..., str] = ask_cloud) -> EscalationResult:
    """Повтор, переформулировка, сильная роль, разрешённое облако, человек."""
    attempts = 0
    history = []
    strategies = [
        ("retry", role, f"Повтори шаг {step.title}. Причина провала: {reason}"),
        ("rephrase", role, f"Реши задачу другим способом: {step.title}. Учти: {reason}"),
        ("stronger", _stronger(role, set(cfg.roles)), f"Выполни шаг {step.title}. Предыдущая попытка не удалась: {reason}"),
    ]
    for level, selected_role, instruction in strategies:
        attempts += 1
        status = run_step(selected_role, instruction)
        history.append(f"{level}: {status}")
        if status == "done":
            return EscalationResult(status, level, attempts, "\n".join(history))
    if project.is_open and confirm_cloud is not None:
        try:
            # В запросе нет файлов проекта или истории; ask_cloud проверит текст и точное подтверждение.
            hint = cloud_call(cfg, project, f"Абстрактная программная задача: {step.title}",
                              confirm=confirm_cloud)
        except CloudBlocked as error:
            history.append(f"cloud: заблокировано ({error})")
        else:
            attempts += 1
            status = run_step(_stronger(role, set(cfg.roles)),
                              f"Реши шаг {step.title}. Подсказка: {hint}")
            history.append(f"cloud: {status}")
            if status == "done":
                return EscalationResult(status, "cloud", attempts, "\n".join(history))
    return EscalationResult("needs_human", "human", attempts, "\n".join(history))
