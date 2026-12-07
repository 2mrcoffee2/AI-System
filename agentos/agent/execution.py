"""Последовательное выполнение проверяемого плана с откатом шага."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from pathlib import Path

from ..core.context import ContextBuilder
from ..tools import Snapshots, Workspace
from .engine import TaskService
from .planner import Plan, PlanStep

MAX_DIAGNOSTIC_CHARS = 2000


def last_verify_diagnostic(store, task_id: str) -> str:
    """F4.3: короткая сводка последней неуспешной проверки задачи (без секретов — только вывод команды).

    Читает последнее завершённое действие стадии «verify» и сжимает его тем же
    классификатором, что движок использует для само-исправления внутри одной задачи
    (`agentos/failures.py`), поэтому текст такой же короткий и по делу.
    """
    from ..core.failures import feedback

    with store.connection() as db:
        row = db.execute(
            "SELECT payload, result FROM actions WHERE task_id=? AND status='finished' "
            "AND json_extract(payload,'$.stage')='verify' ORDER BY rowid DESC LIMIT 1",
            (task_id,)).fetchone()
    if row is None or row["result"] is None:
        return ""
    result = json.loads(row["result"])
    output = (result.get("stdout") or "") + (result.get("stderr") or "")
    if not output.strip():
        return ""
    return feedback(output, timed_out=bool(result.get("timed_out")))[:MAX_DIAGNOSTIC_CHARS]


def _default_run_step(router, data_dir: Path, ws: Workspace, step: PlanStep, context: str,
                      sandbox_image: str | None = None) -> tuple[str, str]:
    service = TaskService(router, data_dir)
    prompt = ContextBuilder(max(256, router.role("coder").num_ctx // 2)).build(
        spec=context, step=f"{step.title}\nФайлы: {', '.join(step.files)}")
    task_id = service.run(prompt, workspace=ws.root, verify=step.verify_cmd,
                          sandbox_image=sandbox_image)
    with service.store.connection() as db:
        status = db.execute("SELECT status FROM tasks WHERE id=?", (task_id,)).fetchone()[0]
    diagnostic = "" if status == "done" else last_verify_diagnostic(service.store, task_id)
    return status, diagnostic


def execute_plan(plan: Plan, router, workspace: str | Path, data_dir: str | Path,
                 context: str = "", run_step: Callable[[PlanStep, Workspace, str], str] | None = None,
                 review: Callable[[PlanStep, str], bool] | None = None,
                 recover: Callable[[PlanStep, str], str] | None = None,
                 sandbox_image: str | None = None,
                 max_diff_chars: int = 12_000,
                 ) -> list[dict]:
    """Выполнить готовые шаги; при ошибке вернуть рабочую папку к предыдущему снимку."""
    ws = Workspace(workspace)
    data = Path(data_dir).resolve()
    digest = hashlib.sha256(os.fsencode(ws.root)).hexdigest()[:24]
    snaps = Snapshots(ws, data / "orchestration" / (digest + ".git"))
    snaps.ensure_repo()
    snaps.snapshot("исходное состояние")
    remaining = {step.id: step for step in plan.steps}
    finished: set[str] = set()
    results: list[dict] = []
    while remaining:
        ready = next(step for step in plan.steps if step.id in remaining
                     and set(step.depends_on) <= finished)
        before = snaps.head()
        diagnostic = ""
        try:
            if run_step is not None:
                status = run_step(ready, ws, context)
            else:
                status, diagnostic = _default_run_step(router, data, ws, ready, context, sandbox_image)
        except Exception:
            snaps.rollback(before)
            raise
        if status == "done":
            diff = snaps.diff_since(before)
            if not diff:
                status = "no_changes"
            elif len(diff) > max_diff_chars:
                status = "diff_too_large"
        if status == "done" and review is not None:
            diff = snaps.diff_since(before)
            if not review(ready, diff):
                status = "critic_failed"
        if status != "done" and recover is not None:
            snaps.rollback(before)
            # F4.3: следующая попытка получает диагностику провала сама, без ручной передачи traceback.
            reason = f"{status}\nПоследний вывод проверки (обрезано):\n{diagnostic}" if diagnostic else status
            status = recover(ready, reason)
            if status == "done":
                diff = snaps.diff_since(before)
                if not diff:
                    status = "no_changes"
                elif len(diff) > max_diff_chars:
                    status = "diff_too_large"
                elif review is not None and not review(ready, diff):
                    status = "critic_failed"
        if status != "done":
            snaps.rollback(before)
            results.append({"id": ready.id, "status": status, "rolled_back": True})
            break
        snaps.snapshot(f"шаг {ready.id}: {ready.title}")
        results.append({"id": ready.id, "status": "done", "rolled_back": False})
        finished.add(ready.id)
        del remaining[ready.id]
    return results
