"""Контракт и загрузка инструментов, созданных агентом."""

from __future__ import annotations

from pathlib import Path, PurePosixPath, PureWindowsPath
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
import yaml


class ToolRights(BaseModel):
    model_config = ConfigDict(extra="forbid")

    network: bool = False
    files: list[str] = Field(default_factory=list)

    @field_validator("network")
    @classmethod
    def no_network(cls, value: bool) -> bool:
        if value:
            raise ValueError("Сеть для сгенерированных инструментов запрещена")
        return value

    @field_validator("files")
    @classmethod
    def safe_files(cls, values: list[str]) -> list[str]:
        for value in values:
            path = PurePosixPath(value)
            if (not value or path.is_absolute() or PureWindowsPath(value).drive
                    or ".." in path.parts or "\\" in value
                    or any(part.casefold() == ".git" or part.casefold().startswith(".env")
                           for part in path.parts)):
                raise ValueError(f"Недопустимое право на файл: {value}")
        return values


class ToolManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    version: str
    description: str = Field(min_length=1)
    input_schema: dict
    output_schema: dict
    rights: ToolRights = Field(default_factory=ToolRights)
    status: Literal["experimental", "trusted"] = "experimental"

    @field_validator("name")
    @classmethod
    def safe_name(cls, value: str) -> str:
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", value):
            raise ValueError("Имя инструмента должно быть безопасным идентификатором")
        return value

    @field_validator("input_schema", "output_schema")
    @classmethod
    def schema_present(cls, value: dict) -> dict:
        if not value or "type" not in value:
            raise ValueError("Нужна JSON-схема с полем type")
        return value


def load_generated_tool(directory: str | Path) -> ToolManifest:
    """Проверить манифест и структуру инструмента без импорта main.py."""
    source = Path(directory)
    root = source.resolve()
    if not root.is_dir() or source.is_symlink():
        raise ValueError("Каталог инструмента отсутствует или является ссылкой")
    for name in ("manifest.yaml", "main.py"):
        file = root / name
        if not file.is_file() or file.is_symlink():
            raise ValueError(f"Отсутствует или небезопасен файл {name}")
    tests = root / "tests"
    if not tests.is_dir() or tests.is_symlink():
        raise ValueError("Отсутствует каталог tests")
    for item in root.rglob("*"):
        if item.is_symlink():
            raise ValueError("Символические ссылки в инструменте запрещены")
    manifest = ToolManifest.model_validate(yaml.safe_load((root / "manifest.yaml").read_text(encoding="utf-8")))
    if manifest.name != root.name:
        raise ValueError("Имя манифеста не совпадает с каталогом")
    return manifest
