"""Последовательная смена моделей, прежде всего coder и heavy."""

from __future__ import annotations


class ModelManager:
    def __init__(self, router):
        self.router = router
        self.current_role: str | None = None
        self.load_seconds: dict[str, list[float]] = {}

    def switch(self, role: str) -> list[str]:
        target = self.router.role(role).model
        heavy_models = {self.router.role(name).model for name in ("coder", "heavy", "vision")
                        if name in self.router.cfg.roles}
        unloaded = []
        for running in self.router.running():
            model = running.get("name") or running.get("model")
            if model != target and model in heavy_models:
                self.router.unload(model)
                unloaded.append(model)
        if self.current_role and self.current_role != role:
            previous = self.router.role(self.current_role).model
            if previous != target and previous not in unloaded:
                self.router.unload(previous)
                unloaded.append(previous)
        self.current_role = role
        return unloaded

    def record_load(self, role: str, seconds: float) -> None:
        self.load_seconds.setdefault(role, []).append(seconds)
