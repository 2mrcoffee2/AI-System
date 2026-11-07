"""Полный путь оркестратора от запроса до проверенного архива."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import uuid
from zipfile import ZipFile, ZIP_DEFLATED

from .critic import review_step
from .execution import execute_plan
from .model_manager import ModelManager
from .orchestrator import intake
from .planner import build_plan
from .tools import DockerExecutor, Snapshots, ToolRegistry, Workspace
from .tools.fs import register_fs_tools
from .tools.base import ToolError


@dataclass(frozen=True)
class Delivery:
    status: str
    workspace: Path
    report: Path | None
    archive: Path | None
    steps: list[dict]


def archive_workspace(ws: Workspace, output: Path) -> Path:
    """Архивировать только допустимые файлы рабочей папки."""
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for path in sorted(ws.root.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            rel = path.relative_to(ws.root).as_posix()
            try:
                ws.resolve(rel)
            except ToolError:
                continue
            archive.write(path, rel)
    return output


def run_orchestrated(prompt: str, router, data_dir: str | Path, *, workspace: str | Path | None = None,
                     no_ask: bool = False, ask: Callable[[str], str] | None = None) -> Delivery:
    """Запустить intake, planner, исполнение, финальную проверку и выдачу."""
    if router.cfg.sandbox.mode != "docker":
        raise ToolError("Оркестратор требует Docker-песочницу.")
    data = Path(data_dir).resolve()
    ws = Workspace(workspace or data / "projects" / uuid.uuid4().hex)
    registry = ToolRegistry()
    register_fs_tools(registry, ws)
    repo_map = registry.call("repo_map", {"max_chars": 6000}).output
    spec = intake(prompt, router, no_ask=no_ask, ask=ask)
    models = ModelManager(router)
    models.switch("heavy")
    plan = build_plan(spec, router, repo_map)
    models.switch("coder")
    sb = router.cfg.sandbox
    executor = DockerExecutor(ws, sb.image, sb.memory, sb.cpus, False)
    def review(step, diff):
        models.switch("heavy")
        verdict = review_step(spec, diff, ws.root, executor, router, require_tests=False)
        models.switch("coder")
        return verdict.passed

    results = execute_plan(plan, router, ws.root, data, context=spec.model_dump_json(), review=review)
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
    archive = archive_workspace(ws, data / "deliveries" / (ws.root.name + ".zip"))
    return Delivery("done", ws.root, report, archive, results)
