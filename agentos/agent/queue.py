"""Очередь программных задач поверх существующей таблицы Store."""

from __future__ import annotations

from ..core.state import Store
from .engine import TaskService


class TaskQueue:
    def __init__(self, store: Store, model_manager=None):
        self.store = store
        self.model_manager = model_manager

    def add(self, request: str, criteria: str = "") -> str:
        return self.store.create(request, criteria)

    def list(self) -> list[dict]:
        return self.store.queued()

    def run_next(self, router, role: str = "coder", service_factory=TaskService) -> str | None:
        row = self.store.claim_next()
        if row is None:
            return None
        try:
            if self.model_manager is not None:
                self.model_manager.switch(role)
            service = service_factory(router, self.store.path.parent)
            service.run(resume=row["id"], role=role)
        except Exception as error:
            self.store.fail_active(row["id"], type(error).__name__)
            raise
        return row["id"]
