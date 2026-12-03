"""Локальный реестр и правила лицензионного профиля."""

from __future__ import annotations

import re
import sysconfig
from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StrictBool

PERMISSIVE = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "MPL-2.0",
              "CC0-1.0", "Unlicense", "PSF-2.0", "Python-2.0"}
Profile = Literal["commercial", "personal"]


class Component(BaseModel):
    model_config = ConfigDict(extra="forbid")

    component: str = Field(min_length=1)
    version: str = Field(min_length=1)
    spdx: str = Field(min_length=1)
    source: str = Field(min_length=1)
    commercial_ok: Literal["yes", "no", "unknown"]
    verified: StrictBool
    checked_on: date
    notes: str = Field(min_length=1)
    use: Literal["bundled", "model", "font", "dynamic", "external"] = "bundled"


class Registry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    components: list[Component] = Field(min_length=1)


def registry_path() -> Path:
    checkout = Path(__file__).resolve().parents[1] / "licenses" / "registry.yaml"
    return checkout if checkout.is_file() else Path(sysconfig.get_path("data")) / "share/agentos/licenses/registry.yaml"


def load_registry(path: Path | None = None) -> list[Component]:
    with (path or registry_path()).open(encoding="utf-8") as stream:
        try:
            registry = Registry.model_validate(yaml.safe_load(stream))
        except yaml.YAMLError as error:
            raise ValueError(f"Некорректный YAML реестра: {error}") from error
    keys = {(entry.component, entry.version) for entry in registry.components}
    if len(keys) != len(registry.components):
        raise ValueError("Повтор компонента и версии в реестре")
    return registry.components


def violation(entry: Component, profile: Profile) -> str:
    if not entry.verified or entry.spdx in {"unknown", "NOASSERTION", "NONE"}:
        return "лицензия не подтверждена"
    if profile == "personal":
        return "" if entry.commercial_ok == "yes" and not violation(entry, "commercial") else (
            "" if re.fullmatch(r"CC-BY-NC(?:-SA)?-(?:3\.0|4\.0)", entry.spdx)
            else "личное использование не подтверждено профилем")
    if entry.commercial_ok != "yes":
        return "коммерческое использование не подтверждено"
    license_id = entry.spdx
    if (
        license_id in PERMISSIVE
        or license_id == "OFL-1.1" and entry.use == "font"
        or re.fullmatch(r"LGPL-(?:2\.0|2\.1|3\.0)-(?:only|or-later)", license_id) and entry.use == "dynamic"
        or re.fullmatch(r"(?:GPL-[123]\.0|AGPL-3\.0)-(?:only|or-later)", license_id) and entry.use == "external"
        or license_id == "GPL-2.0-or-later WITH CGAL-exception" and entry.use == "external"
    ):
        return ""
    return "лицензия или способ использования вне профиля"


def check(profile: Profile = "commercial", *, path: Path | None = None) -> int:
    rows = [("Компонент", "Версия", "SPDX", "Проверка")]
    failed = False
    for entry in load_registry(path):
        reason = violation(entry, profile)
        failed |= bool(reason)
        rows.append((entry.component, entry.version, entry.spdx, reason or "OK"))
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    print(f"Профиль {profile}")
    for row in rows:
        print(" | ".join(value.ljust(width) for value, width in zip(row, widths, strict=True)).rstrip())
    return int(failed)
