"""Очередь программных задач поверх существующей таблицы Store."""

from __future__ import annotations

from .engine import TaskService
from .state import Store


class TaskQueue:
    def __init__(self, store: Store, model_manager=None):
        self.store = store
        self.model_manager = model_manager

    def add(self, request: str, criteria: str = "", project_id: str | None = None) -> str:
        return self.store.create(request, criteria, project_id=project_id)

    def list(self) -> list[dict]:
        return self.store.queued()

    def run_next(self, router, role: str = "coder", service_factory=TaskService) -> str | None:
        row = self.store.claim_next()
        if row is None:
            return None
        from .resources import resource_problem
        cfg = router.cfg.resources
        problem = resource_problem(self.store.path.parent, cfg.min_free_memory_mb,
                                   cfg.min_free_disk_mb)
        if problem:
            self.store.transition(row["id"], "paused")
            with self.store.connection() as db:
                self.store._event(db, row["id"], "resources", {"reason": problem})
            return row["id"]
        if self.model_manager is not None:
            self.model_manager.switch(role)
        service = service_factory(router, self.store.path.parent)
        service.run(resume=row["id"], role=role)
        return row["id"]
