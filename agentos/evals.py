"""Загрузка и изолированная проверка задач evals."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import shutil

import yaml
from pydantic import BaseModel, Field

from .tools import DockerExecutor, Workspace
from .tools.sandbox import ExecResult


class EvalMeta(BaseModel):
    verify: str = Field(min_length=1)
    hidden_verify: str = Field(default="python -m pytest -q", min_length=1)
    max_steps: int = Field(default=24, ge=1, le=200)
    timeout_s: int = Field(default=1800, ge=1)
    tags: list[str] = Field(default_factory=list)
    difficulty: str = Field(default="medium")
    expected_status: str = Field(default="done")


@dataclass(frozen=True)
class EvalTask:
    id: str
    root: Path
    prompt: str
    meta: EvalMeta


def load_eval_task(root: str | Path) -> EvalTask:
    """Проверить структуру задачи до доступа агента к её файлам."""
    path = Path(root).resolve()
    for name in ("task.md", "meta.yaml"):
        if not (path / name).is_file() or (path / name).is_symlink():
            raise ValueError(f"Задача {path.name}: отсутствует или небезопасен {name}")
    for name in ("setup", "hidden_tests"):
        if not (path / name).is_dir() or (path / name).is_symlink():
            raise ValueError(f"Задача {path.name}: отсутствует или небезопасен каталог {name}")
    for child in path.rglob("*"):
        if child.is_symlink():
            raise ValueError(f"Задача {path.name}: символические ссылки запрещены")
    prompt = (path / "task.md").read_text(encoding="utf-8").strip()
    if not prompt:
        raise ValueError(f"Задача {path.name}: пустая формулировка")
    meta = EvalMeta.model_validate(yaml.safe_load((path / "meta.yaml").read_text(encoding="utf-8")))
    return EvalTask(path.name, path, prompt, meta)


def _copy_tree(source: Path, ws: Workspace) -> None:
    for item in source.rglob("*"):
        if item.is_symlink():
            raise ValueError("Символические ссылки в задаче eval запрещены")
        target = ws.resolve(item.relative_to(source).as_posix(), writable=True)
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif item.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)


def stage_eval(task: EvalTask, workspace: str | Path) -> Workspace:
    """Скопировать только стартовые файлы, без скрытых проверок."""
    ws = Workspace(workspace)
    _copy_tree(task.root / "setup", ws)
    return ws


def verify_hidden(task: EvalTask, ws: Workspace, executor: DockerExecutor) -> ExecResult:
    """После работы агента добавить скрытые тесты и проверить в песочнице."""
    hidden = task.root / "hidden_tests"
    target = ws.resolve("hidden_tests", writable=True)
    target.mkdir(exist_ok=True)
    _copy_tree(hidden, Workspace(target))
    return executor.run(task.meta.hidden_verify, task.meta.timeout_s)
