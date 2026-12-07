"""Загрузка и изолированная проверка задач evals."""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from ..core import stacks
from ..tools import DockerExecutor, Workspace
from ..tools.sandbox import ExecResult
from .engine import TaskService


class EvalMeta(BaseModel):
    verify: str = Field(min_length=1)
    hidden_verify: str = Field(default="python -m pytest -q", min_length=1)
    max_steps: int = Field(default=24, ge=1, le=200)
    timeout_s: int = Field(default=1800, ge=1)
    tags: list[str] = Field(default_factory=list)
    difficulty: Literal["easy", "medium", "hard"] = Field(default="medium")
    expected_status: Literal["done", "gave_up"] = Field(default="done")
    # Стек из реестра: задаёт образ, проверку auto и рецепт задачи.
    stack: str = Field(default="python", min_length=1, max_length=40)
    # Куда копируются скрытые проверки: для Unity — внутрь Assets/, чтобы компилироваться вместе со скриптами.
    hidden_dir: str = Field(default="hidden_tests", pattern=r"^[A-Za-z][\w.-]*(?:/[A-Za-z][\w.-]*)*$")


@dataclass(frozen=True)
class EvalTask:
    id: str
    root: Path
    prompt: str
    meta: EvalMeta


def reliability_metrics(results: list[dict], repeat: int) -> dict:
    """Доля успеха первого прогона и доля задач с успехом во всех повторах."""
    grouped: dict[str, list[bool]] = {}
    for row in results:
        grouped.setdefault(row["id"], []).append(bool(row["success"]))
    complete = [values for values in grouped.values() if len(values) >= repeat]
    if not complete:
        return {"pass_at_1": 0.0, "pass_power_k": 0.0, "tasks": 0, "repeat": repeat}
    return {"pass_at_1": sum(values[0] for values in complete) / len(complete),
            "pass_power_k": sum(all(values[:repeat]) for values in complete) / len(complete),
            "tasks": len(complete), "repeat": repeat}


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
    stacks.require(meta.stack)
    return EvalTask(path.name, path, prompt, meta)


def eval_executor(task: EvalTask, ws: Workspace, sandbox) -> DockerExecutor:
    """Песочница скрытой проверки: образ стека задачи, без сети."""
    image = stacks.get(task.meta.stack).image_or(sandbox.image)
    return DockerExecutor(ws, image, sandbox.memory, sandbox.cpus, False)


def dry_run(tasks: list[EvalTask], default_image: str) -> list[str]:
    """План прогона без модели и Docker: что и какой командой будет проверено."""
    lines = []
    for task in tasks:
        stack = stacks.require(task.meta.stack)
        hidden = [item for item in (task.root / "hidden_tests").rglob("*") if item.is_file()]
        reference = ([item for item in (task.root / "reference").rglob("*") if item.is_file()]
                     if (task.root / "reference").is_dir() else [])
        lines.append(f"{task.id}: стек={stack.name} образ={stack.image_or(default_image)} "
                     f"проверка={task.meta.verify!r} скрытая={task.meta.hidden_verify!r} "
                     f"скрытых файлов={len(hidden)} → {task.meta.hidden_dir}/ эталон={len(reference)} "
                     f"шагов≤{task.meta.max_steps}")
    return lines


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
    target = ws.resolve(task.meta.hidden_dir, writable=True)
    target.mkdir(parents=True, exist_ok=True)
    _copy_tree(hidden, Workspace(target))
    return executor.run(task.meta.hidden_verify, task.meta.timeout_s)


def _file_digest(ws: Workspace, hidden_dir: str = "hidden_tests") -> dict[str, str]:
    """Состояние файлов без скрытых проверок и git-метаданных."""
    result = {}
    for path in ws.root.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        rel = path.relative_to(ws.root).as_posix()
        if rel.startswith(hidden_dir + "/") or ".git" in path.parts:
            continue
        result[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def run_eval_task(task: EvalTask, router, role: str, data_dir: str | Path,
                  use_memory: bool = True) -> dict:
    """Запустить агента, затем скрытые проверки и записать измерения."""
    data = Path(data_dir).resolve()
    ws = stage_eval(task, data / "workspaces" / (task.id + "-" + uuid.uuid4().hex[:8]))
    original = _file_digest(ws, task.meta.hidden_dir)
    service = TaskService(router, data)
    started = time.monotonic()
    task_id = service.run(task.prompt, role=role, max_steps=task.meta.max_steps,
                          timeout_s=task.meta.timeout_s, verify=task.meta.verify,
                          workspace=ws.root, use_memory=use_memory, stack=task.meta.stack)
    elapsed = time.monotonic() - started
    with service.store.connection() as db:
        status = db.execute("SELECT status FROM tasks WHERE id=?", (task_id,)).fetchone()[0]
    changed = _file_digest(ws, task.meta.hidden_dir) != original
    hidden_passed = False
    if task.meta.expected_status == "gave_up":
        success = status == "gave_up"
    else:
        if status == "done" and changed:
            hidden_passed = verify_hidden(task, ws, eval_executor(task, ws, router.cfg.sandbox)).exit_code == 0
        success = status == "done" and changed and hidden_passed
    events = service.store.events(task_id, limit=1000)
    metrics = [json.loads(event["payload"]) for event in events
               if event["component"] == "model_metrics"]
    return {"id": task.id, "task_id": task_id, "role": role, "memory": use_memory,
            "success": success,
            "status": status, "changed": changed, "hidden_passed": hidden_passed,
            "steps": len([event for event in events if event["component"] == "checkpoint"]),
            "prompt_tokens": sum(item.get("prompt_tokens", 0) for item in metrics),
            "completion_tokens": sum(item.get("completion_tokens", 0) for item in metrics),
            "elapsed_s": round(elapsed, 2)}


def save_eval_results(results: list[dict], output: str | Path) -> Path:
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"created": datetime.now(UTC).isoformat(), "results": results}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def compare_eval_results(first: str | Path, second: str | Path) -> list[dict]:
    old = {row["id"]: row for row in json.loads(Path(first).read_text(encoding="utf-8"))["results"]}
    new = {row["id"]: row for row in json.loads(Path(second).read_text(encoding="utf-8"))["results"]}
    return [{"id": id_, "before": old[id_]["success"], "after": new[id_]["success"]}
            for id_ in sorted(old.keys() & new.keys()) if old[id_]["success"] != new[id_]["success"]]


def validate_reference(task: EvalTask, executor_factory) -> tuple[bool, bool]:
    """Проверить эталон и пустой старт через предоставленный исполнитель песочницы."""
    if task.meta.expected_status == "gave_up":
        return True, True
    with tempfile.TemporaryDirectory(prefix="agentos-eval-") as directory:
        root = Path(directory)
        reference_ws = stage_eval(task, root / "reference")
        _copy_tree(task.root / "reference", reference_ws)
        reference_passes = verify_hidden(task, reference_ws, executor_factory(reference_ws)).exit_code == 0
        empty_ws = stage_eval(task, root / "empty")
        empty_fails = verify_hidden(task, empty_ws, executor_factory(empty_ws)).exit_code != 0
        return reference_passes, empty_fails
