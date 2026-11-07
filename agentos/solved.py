"""Единое правило успешного завершения программной задачи."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RunChecks:
    verify_exit_code: int
    verify_timed_out: bool
    critic_passed: bool
    final_review_passed: bool


def is_solved(run: RunChecks) -> bool:
    """Успех требует зелёной команды, Critic и финального обзора."""
    return (run.verify_exit_code == 0 and not run.verify_timed_out
            and run.critic_passed and run.final_review_passed)
