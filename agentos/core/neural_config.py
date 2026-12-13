"""Настройки будущих локальных адаптеров 3D."""

from typing import Annotated, Literal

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
    profile: Literal["commercial", "personal"] = "commercial"
    model_dir: str = Field(default="", max_length=1000)
    image_id: str | None = Field(default=None, pattern=r"^sha256:[a-f0-9]{64}$")
    memory_gb: int | None = Field(default=None, ge=4, le=24)
    license_approval: str | None = Field(default=None, pattern=r"^geometry:[a-f0-9]{64}$")
    timeout_s: int = Field(default=600, ge=1, le=1800)


class Neural3DCfg(BaseModel):
    model_config = ConfigDict(extra="forbid")
    providers: dict[ProviderId, NeuralProviderCfg] = Field(default_factory=dict)
    _local_enabled: frozenset[str] = PrivateAttr(default_factory=frozenset)
    _local_personal: frozenset[str] = PrivateAttr(default_factory=frozenset)
    _local_approvals: dict[str, str] = PrivateAttr(default_factory=dict)

    def read_local_enablement(self, local):
        """Только конфигурация владельца может выставить разрешение."""
        entries = local.get("neural_3d") or {}
        self._local_approvals = {}
        self._local_personal = frozenset()
        if isinstance(entries, dict) and isinstance(entries.get("providers"), dict):
            self._local_approvals = {
                name: entry["license_approval"] for name, entry in entries["providers"].items()
                if isinstance(entry, dict) and isinstance(entry.get("license_approval"), str)
            }
            self._local_personal = frozenset(name for name, entry in entries["providers"].items()
                                             if isinstance(entry, dict) and entry.get("profile") == "personal")
            self._local_enabled = frozenset(
                name for name, entry in entries["providers"].items()
                if isinstance(entry, dict) and entry.get("enabled") is True
            )
        else:
            self._local_enabled = frozenset()

    def enabled_by_owner(self, name):
        entry = self.providers.get(name)
        return bool(entry and entry.enabled and name in self._local_enabled)

    def personal_by_owner(self, name):
        return (self.enabled_by_owner(name) and name in self._local_personal
                and self.providers[name].profile == "personal")

    def owner_approval(self, name):
        if self.enabled_by_owner(name):
            value = self.providers[name].license_approval
            if value == self._local_approvals.get(name):
                return value
        return None
