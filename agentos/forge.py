"""Контракт и загрузка инструментов, созданных агентом."""

from __future__ import annotations

from pathlib import Path, PurePosixPath, PureWindowsPath
import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
import yaml

from .tools import DockerExecutor, Workspace
from .tools.base import ToolError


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
            if value.startswith("$") and re.fullmatch(r"\$[a-z][a-z0-9_]*", value):
                continue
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
    status: Literal["experimental", "trusted", "revoked"] = "experimental"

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


def run_generated_tool(directory: str | Path, ws: Workspace, sandbox_cfg, arguments: dict) -> dict:
    """Запустить main.py в Docker с закрытой сетью и JSON-контрактом."""
    manifest = load_generated_tool(directory)
    if manifest.status == "revoked":
        raise ToolError("Инструмент отозван")
    if manifest.input_schema.get("type") != "object" or manifest.output_schema.get("type") != "object":
        raise ToolError("Инструмент должен принимать и возвращать JSON-объект.")
    required = manifest.input_schema.get("required", [])
    missing = [name for name in required if name not in arguments]
    if missing:
        raise ToolError("Не заданы аргументы: " + ", ".join(missing))
    executor = DockerExecutor(ws, sandbox_cfg.image, sandbox_cfg.memory, sandbox_cfg.cpus, False)
    allowed_files = []
    for entry in manifest.rights.files:
        if entry.startswith("$"):
            value = arguments.get(entry[1:])
            if not isinstance(value, str):
                raise ToolError(f"Нужен строковый путь в аргументе {entry[1:]}")
            allowed_files.append(value)
        else:
            allowed_files.append(entry)
    result = executor.run_tool_json(Path(directory), json.dumps(arguments, ensure_ascii=False),
                                    sandbox_cfg.max_timeout_s, allowed_files)
    if result.exit_code != 0 or result.timed_out:
        raise ToolError(f"Инструмент завершился с кодом {result.exit_code}: {result.stderr[:400]}")
    try:
        output = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise ToolError("Инструмент вернул некорректный JSON.") from error
    if not isinstance(output, dict):
        raise ToolError("Инструмент должен вернуть JSON-объект.")
    if isinstance(output.get("error"), str):
        raise ToolError(output["error"][:400])
    return output
