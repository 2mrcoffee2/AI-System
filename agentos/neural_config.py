"""Настройки будущих локальных адаптеров 3D."""

from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    StrictBool,
    StringConstraints,
)

ProviderId = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{1,31}$")]


class NeuralProviderCfg(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool = False
    model_dir: str = Field(default="", max_length=1000)
    timeout_s: int = Field(default=600, ge=1, le=1800)


class Neural3DCfg(BaseModel):
    model_config = ConfigDict(extra="forbid")
    providers: dict[ProviderId, NeuralProviderCfg] = Field(default_factory=dict)
    _local_enabled: frozenset[str] = PrivateAttr(default_factory=frozenset)

    def read_local_enablement(self, local):
        """Только конфигурация владельца может выставить разрешение."""
        entries = local.get("neural_3d") or {}
        if isinstance(entries, dict) and isinstance(entries.get("providers"), dict):
            self._local_enabled = frozenset(
                name for name, entry in entries["providers"].items()
                if isinstance(entry, dict) and entry.get("enabled") is True
            )
        else:
            self._local_enabled = frozenset()

    def enabled_by_owner(self, name):
        entry = self.providers.get(name)
        return bool(entry and entry.enabled and name in self._local_enabled)
