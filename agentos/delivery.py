"""Полный путь оркестратора от запроса до проверенного архива."""

from __future__ import annotations

import hashlib
import os
import shutil
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from .critic import review_step
from .engine import TaskService
from .escalation import resolve_failure
from .execution import execute_plan
from .model_manager import ModelManager
from .orchestrator import intake
from .planner import build_plan
from .project import load_project
from .recipes import RecipeManager
from .state import Store
from .tools import DockerExecutor, Snapshots, ToolRegistry, Workspace
from .tools.base import ToolError
from .tools.fs import register_fs_tools
from .tools.sandbox import image_for_stack


@dataclass(frozen=True)
class Delivery:
    status: str
    workspace: Path
    report: Path | None
    archive: Path | None
    steps: list[dict]


def archive_workspace(ws: Workspace, output: Path) -> Path:
    """Архивировать только допустимые файлы рабочей папки."""
    destination = output.resolve()
    if destination == ws.root or ws.root in destination.parents:
        raise ToolError("Архив должен храниться вне рабочей папки проекта")
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for path in sorted(ws.root.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            rel = path.relative_to(ws.root).as_posix()
            if any(part in {".agentos-deps", ".agentos-node", "node_modules", ".git",
                            "__pycache__", ".pytest_cache", ".venv"}
                   for part in Path(rel).parts):
                continue
            try:
                ws.resolve(rel)
            except ToolError:
                continue
            with ws.open_file(rel, "rb") as source, archive.open(rel, "w") as target:
                shutil.copyfileobj(source, target)
    return output


def ensure_delivery_files(ws: Workspace, stack: str) -> None:
    """Добавить инструкции запуска и Dockerfile, когда структура сервиса известна."""
    text = stack.lower()
    readme = ws.resolve("README.md")
    if not readme.exists():
        if "node" in text or "typescript" in text or "javascript" in text:
            launch = "npm install && npm start"
        elif "fastapi" in text:
            entry = "app" if ws.resolve("app.py").is_file() else "main"
            launch = f"pip install -r requirements.txt && uvicorn {entry}:app"
        elif "flask" in text:
            entry = "app.py" if ws.resolve("app.py").is_file() else "main.py"
            launch = f"pip install -r requirements.txt && flask --app {entry} run"
        else:
            launch = "Смотрите точку входа проекта и команды проверки в REPORT.md."
        readme.write_text("# Проект Agent-OS\n\n## Запуск\n\n" + launch + "\n",
                          encoding="utf-8", newline="\n")
    dockerfile = ws.resolve("Dockerfile")
    dockerignore = ws.resolve(".dockerignore")
    if not dockerignore.exists():
        dockerignore.write_text(".env\n.env.*\n.git\n.agentos-deps\n.agentos-node\nnode_modules\n",
                                encoding="utf-8", newline="\n")
    if dockerfile.exists():
        return
    if ("node" in text or "typescript" in text or "javascript" in text) and ws.resolve("package.json").is_file():
        dockerfile.write_text(
            "FROM node:22-bookworm-slim\nWORKDIR /app\nCOPY package*.json ./\n"
            "RUN npm ci --ignore-scripts\nCOPY . .\nCMD [\"npm\", \"start\"]\n",
            encoding="utf-8", newline="\n")
    elif ("fastapi" in text or "flask" in text) and ws.resolve("requirements.txt").is_file():
        entry = "app" if ws.resolve("app.py").is_file() else "main"
        command = (f"uvicorn {entry}:app --host 0.0.0.0" if "fastapi" in text
                   else f"flask --app {entry}.py run --host 0.0.0.0")
        dockerfile.write_text(
            "FROM python:3.12-slim\nWORKDIR /app\nCOPY requirements.txt ./\n"
            "RUN pip install --no-cache-dir -r requirements.txt\nCOPY . .\n"
            + f"CMD {command}\n", encoding="utf-8", newline="\n")


def run_orchestrated(prompt: str, router, data_dir: str | Path, *, workspace: str | Path | None = None,
                     no_ask: bool = False, ask: Callable[[str], str] | None = None,
                     confirm_cloud: Callable[[str], bool] | None = None) -> Delivery:
    """Запустить intake, planner, исполнение, финальную проверку и выдачу."""
    if router.cfg.sandbox.mode != "docker":
        raise ToolError("Оркестратор требует Docker-песочницу.")
    data = Path(data_dir).resolve()
    ws = Workspace(workspace or data / "projects" / uuid.uuid4().hex)
    registry = ToolRegistry()
    register_fs_tools(registry, ws)
    repo_budget = min(12_000, max(3_000, router.role("heavy").num_ctx // 3))
    repo_map = registry.call("repo_map", {"max_chars": repo_budget}).output
    spec = intake(prompt, router, no_ask=no_ask, ask=ask)
    sandbox_image = image_for_stack(spec.stack, router.cfg.sandbox.image)
    recipes = RecipeManager(router.cfg.root / "skills", Store(data / "state.sqlite"), router)
    recipes.load()
    selected_recipes = recipes.select(spec.goal, max_tokens=800)
    models = ModelManager(router)
    models.switch("heavy")
    plan = build_plan(spec, router, repo_map, selected_recipes)
    models.switch("coder")
    sb = router.cfg.sandbox
    executor = DockerExecutor(ws, sandbox_image, sb.memory, sb.cpus, False)
    def review(step, diff):
        models.switch("heavy")
        verdict = review_step(spec, diff, ws.root, executor, router, require_tests=False)
        models.switch("coder")
        return verdict.passed

    def recover(step, reason):
        project = load_project(ws.root, router.cfg)
        digest = hashlib.sha256(os.fsencode(ws.root)).hexdigest()[:24]
        recovery_snaps = Snapshots(ws, data / "orchestration" / (digest + ".git"))
        baseline = recovery_snaps.head()

        def attempt(role, instruction):
            models.switch(role)
            service = TaskService(router, data)
            task_id = service.run(instruction, role=role, workspace=ws.root,
                                  verify=step.verify_cmd, sandbox_image=sandbox_image)
            status = service.store.task(task_id)["status"]
            if status != "done":
                recovery_snaps.rollback(baseline)
            return status

        result = resolve_failure(step, reason, "coder", router.cfg, project,
                                 attempt, confirm_cloud)
        return result.status

    results = execute_plan(plan, router, ws.root, data, context=spec.model_dump_json(),
                           review=review, recover=recover, sandbox_image=sandbox_image)
    if len(results) != len(plan.steps) or any(row["status"] != "done" for row in results):
        return Delivery("failed", ws.root, None, None, results)
    digest = hashlib.sha256(os.fsencode(ws.root)).hexdigest()[:24]
    snaps = Snapshots(ws, data / "orchestration" / (digest + ".git"))
    diff = snaps.diff_since(f"HEAD~{len(results)}")
    models.switch("heavy")
    final = review_step(spec, diff, ws.root, executor, router)
    if not final.passed:
        return Delivery("final_review_failed", ws.root, None, None, results)
    report = ws.root / "REPORT.md"
    report.write_text(
        "# Отчёт о проекте\n\n"
        + f"## Сделано\n\n{spec.goal}\n\n"
        + "## Проверка\n\n"
        + "\n".join(f"- {step.title}: {step.verify_cmd}" for step in plan.steps)
        + "\n- Финальная проверка: Critic, ruff, pytest.\n\n"
        + "## Допущения\n\n" + ("\n".join(f"- {item}" for item in spec.assumptions) or "Нет")
        + "\n\n## Ограничения\n\n" + ("\n".join(f"- {item}" for item in spec.constraints) or "Нет")
        + "\n\n## Как запустить\n\nСмотрите README.md проекта и команды проверки выше.\n",
        encoding="utf-8",
    )
    ensure_delivery_files(ws, spec.stack)
    archive = archive_workspace(ws, data / "deliveries" / (ws.root.name + ".zip"))
    return Delivery("done", ws.root, report, archive, results)
