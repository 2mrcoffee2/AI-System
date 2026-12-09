"""Маршруты задач, проектов, подтверждений и событий. Выделено из panel.py (P5).

Маршруты перенесены как были: авторизация у каждого своя
(`dependencies=[Depends(authorize)]`), групповой зависимости у роутера нет —
иначе изменился бы состав защищённых путей.
"""

from __future__ import annotations

import asyncio
import json
import shlex
import sqlite3
import subprocess
import time
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx
from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import (
    StreamingResponse,
)

from ..core import stacks
from ..core.paths import (
    ProjectPathError,
    ProjectPathMissing,
    project_directory_available,
    to_windows_path,
    to_wsl_path,
)
from ..core.state import STATES
from ..core.task_view import GPU_WAIT_SQL, frame_time, public_status
from ..core.unity import resolve as unity_references
from ..studios.scene.model_versions import details as scene_version
from ..tools import Snapshots, Workspace
from ..tools.base import ToolError
from .media_common import installed_roles
from .project_admin import PANEL_PROJECT_LOCK, ProjectConflict
from .schemas import (
    ApprovalDecision,
    NewProject,
    NewTask,
    ProjectDeletion,
    ProjectEdit,
    SyncDecision,
)
from .worker import ApprovalStale

SSE_PAGE, SSE_TICK_S, SSE_FALLBACK_S = 100, 0.05, 0.5



def register_task_routes(app, worker, authorize, projects, administration, router):
    """Те же маршруты и в том же порядке, что раньше регистрировались в create_app."""
    def check_ui_project(db, project_id):
        if not db.execute("SELECT 1 FROM projects WHERE id=? AND archived=0", (project_id,)).fetchone():
            raise HTTPException(404, "Проект не найден")

    @app.get("/projects/{project_id}/ui-state", dependencies=[Depends(authorize)])
    def read_ui_state(project_id: str):
        with worker.store.connection() as db:
            check_ui_project(db, project_id)
            return {row["section"]: json.loads(row["value"]) for row in db.execute(
                "SELECT section,value FROM project_ui_state WHERE project_id=?", (project_id,))}

    @app.put("/projects/{project_id}/ui-state/{section}", dependencies=[Depends(authorize)])
    async def write_ui_state(project_id: str, section: Literal["code", "scene", "image"], request: Request):
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 160_000:
                raise HTTPException(413, "Черновик превышает допустимый размер")
            body.extend(chunk)
        try:
            value = json.loads(body)
            if not isinstance(value, dict) or len(value) > 40 or any(
                    not isinstance(key, str) or len(key) > 80 or not isinstance(item, (str, int, bool, type(None)))
                    for key, item in value.items()):
                raise ValueError("Неверный формат черновика")
        except (ValueError, RecursionError) as error:
            raise HTTPException(422, "Неверный формат черновика") from error
        with worker.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            check_ui_project(db, project_id)
            task_id = value.get("taskId")
            if task_id and not db.execute("SELECT 1 FROM tasks WHERE id=? AND project_id=? AND kind=?",
                                          (task_id, project_id, section)).fetchone():
                raise HTTPException(404, "Задача проекта не найдена")
            db.execute("INSERT INTO project_ui_state VALUES(?,?,?) ON CONFLICT(project_id,section) "
                       "DO UPDATE SET value=excluded.value", (project_id, section, json.dumps(value, ensure_ascii=False)))
        return {"saved": True}

    @app.get("/stacks", dependencies=[Depends(authorize)])
    def stack_list() -> dict:
        """Стеки для выбора в панели и шаблоны проектов из единого реестра."""
        return {"default": stacks.DEFAULT, "templates": stacks.templates(),
                "stacks": [{"name": item.name, "title": item.title, "image": item.image_or(router.cfg.sandbox.image)}
                           for item in stacks.panel_stacks()],
                "planned": [{"name": item.name, "title": item.title, "note": item.note}
                            for item in stacks.STACKS.values() if not item.implemented],
                "unity": {"version": router.cfg.unity.version,
                          "references": unity_references(router.cfg, worker.data_dir).status()}}

    @app.get("/status/roles", dependencies=[Depends(authorize)])
    def roles_status() -> dict:
        try:
            return installed_roles(router)
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return dict.fromkeys(router.cfg.roles, False)

    @app.get("/projects", dependencies=[Depends(authorize)])
    def list_projects(include_archived: bool = False) -> list[dict]:
        with worker.store.connection() as db:
            counts = {row["project_id"]: row["count"] for row in db.execute(
                "SELECT project_id,COUNT(*) AS count FROM tasks WHERE status IN "
                "('queued','running','awaiting_approval','cancel_requested') GROUP BY project_id")}
            metadata = {item["project_id"]: dict(item) for item in db.execute("SELECT * FROM project_metadata")}
        return [{**row, **metadata.get(row["id"], {}), "active_tasks": counts.get(row["id"], 0),
                 "available": project_directory_available(Path(row["wsl_path"])),
                 "sync": ("direct" if row["mode_sync"] == "direct" else
                          "ready" if (worker.data_dir / "projects" / row["id"] / "sync-manifest.json").is_file()
                          else "missing")}
                for row in projects.list(include_archived)]

    @app.get("/status", dependencies=[Depends(authorize)])
    def backend_status() -> dict:
        """Проверить только локальную Ollama коротким запросом без модели."""
        base = router.cfg.ollama.base_url
        if urlsplit(base).hostname not in {"localhost", "127.0.0.1"}:
            return {"backend": "ok", "ollama": "не проверена: адрес не локальный"}
        try:
            response = httpx.get(base.rstrip("/") + "/api/tags", timeout=2, trust_env=False)
            response.raise_for_status()
        except (httpx.HTTPError, ValueError):
            return {"backend": "ok", "ollama": "недоступна"}
        return {"backend": "ok", "ollama": "доступна"}

    @app.get("/worker", dependencies=[Depends(authorize)])
    def worker_status() -> dict:
        return {**worker.health(), "counts": worker.counts(), "active_task_id": worker.active_task_id}

    @app.post("/projects", dependencies=[Depends(authorize)])
    def add_project(project: NewProject) -> dict:
        try:
            identifier = projects.add(project.name, project.path, project.mode,
                                      template=project.template)
        except (ValueError, OSError, RuntimeError) as error:
            raise HTTPException(400, str(error)) from error
        return projects.use(identifier)

    @app.get("/fs/check", dependencies=[Depends(authorize)])
    def check_windows_path(path: str) -> dict:
        """Проверить папку до регистрации, не меняя список разрешённых корней."""
        try:
            folder = to_wsl_path(path, repo_root=router.cfg.root,
                                 data_dir=worker.data_dir)
            parent = folder.parent
            allowed = any(root in folder.parents for root in projects.allowed_roots())
            windows_parent = to_windows_path(parent)
            allow_command = (None if parent.parent == Path("/mnt")
                             else "agentos project allow " + shlex.quote(windows_parent))
            return {"path": to_windows_path(folder), "wsl_path": str(folder),
                    "exists": folder.is_dir(), "allowed": allowed,
                    "root": windows_parent, "allow_command": allow_command}
        except (ProjectPathError, OSError) as error:
            raise HTTPException(400, str(error)) from error

    def manage_project(operation, *args):
        try:
            return operation(*args)
        except ProjectPathMissing:
            raise
        except KeyError as error:
            raise HTTPException(404, "Проект не найден") from error
        except PermissionError as error:
            raise HTTPException(403, str(error)) from error
        except (ProjectConflict, sqlite3.IntegrityError) as error:
            detail = str(error) if isinstance(error, ProjectConflict) else "Имя проекта уже используется"
            raise HTTPException(409, detail) from error
        except (ValueError, RuntimeError) as error:
            raise HTTPException(400, str(error)) from error
        except OSError as error:
            raise HTTPException(409, "Внутренняя папка проекта недоступна") from error

    @app.get("/projects/{project_id}", dependencies=[Depends(authorize)])
    def project_details(project_id: str):
        return manage_project(administration.details, project_id)

    @app.get("/projects/{project_id}/overview", dependencies=[Depends(authorize)])
    def project_overview(project_id: str):
        return manage_project(administration.overview, project_id)

    @app.patch("/projects/{project_id}", dependencies=[Depends(authorize)])
    def edit_project(project_id: str, value: ProjectEdit):
        return manage_project(administration.update, project_id, value)

    @app.post("/projects/{project_id}/archive", dependencies=[Depends(authorize)])
    def archive_project(project_id: str):
        return manage_project(administration.archive, project_id, True)

    @app.post("/projects/{project_id}/restore", dependencies=[Depends(authorize)])
    def restore_project(project_id: str):
        return manage_project(administration.archive, project_id, False)

    @app.delete("/projects/{project_id}", dependencies=[Depends(authorize)])
    def delete_project(project_id: str, value: ProjectDeletion):
        manage_project(administration.delete, project_id, value.name, value.detach)
        return {"ok": True}

    @app.post("/projects/{project_id}/use", dependencies=[Depends(authorize)])
    def use_project(project_id: str) -> dict:
        try:
            return projects.use(project_id)
        except KeyError as error:
            raise HTTPException(404, "Проект не найден") from error
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/fs/browse", dependencies=[Depends(authorize)])
    def browse(path: str | None = None) -> dict:
        if path is None:
            return {"path": None, "directories": [to_windows_path(root)
                    for root in projects.allowed_roots()]}
        try:
            directory = to_wsl_path(path, repo_root=router.cfg.root,
                                    data_dir=worker.data_dir)
            if not any(directory == root or root in directory.parents
                       for root in projects.allowed_roots()):
                raise ProjectPathError("Папка вне разрешённых корней")
            if not directory.is_dir():
                raise ProjectPathError("Папка не существует")
            children = [to_windows_path(item) for item in sorted(directory.iterdir())
                        if item.is_dir() and not item.is_symlink()]
            return {"path": to_windows_path(directory), "directories": children}
        except (ProjectPathError, OSError) as error:
            raise HTTPException(400, str(error)) from error

    @app.post("/fs/select-windows", dependencies=[Depends(authorize)])
    def select_windows() -> dict:
        script = ("[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
                  "Add-Type -AssemblyName System.Windows.Forms; "
                  "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
                  "if ($d.ShowDialog() -eq 'OK') { [Console]::Write($d.SelectedPath) }")
        try:
            result = subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-Command", script],
                                    capture_output=True, encoding="utf-8", errors="replace",
                                    timeout=120, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise HTTPException(503, "Диалог Windows недоступен; введите путь вручную") from error
        if result.returncode:
            raise HTTPException(503, "Диалог Windows недоступен в этом режиме; введите путь вручную")
        if not result.stdout.strip():
            raise HTTPException(400, "Выбор папки отменён")
        selected = result.stdout.strip()
        try:
            folder = to_wsl_path(selected, repo_root=router.cfg.root,
                                 data_dir=worker.data_dir)
        except ProjectPathError as error:
            raise HTTPException(400, str(error)) from error
        return {"path": to_windows_path(folder)}

    @app.post("/tasks", dependencies=[Depends(authorize)])
    def create_task(task: NewTask) -> dict:
        if worker.thread is not None and not worker.thread.is_alive():
            raise HTTPException(503, "Worker панели остановлен. Перезапустите сервер.")
        try:
            return {"id": worker.add(task)}
        except KeyError as error:
            raise HTTPException(404, "Проект не найден") from error
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/tasks", dependencies=[Depends(authorize)])
    def list_tasks(project_id: str | None = None, unassigned: bool = False,
                   kind: str = "code", status: str | None = None, archived: bool = False,
                   limit: int = Query(100, ge=1, le=100), offset: int = Query(0, ge=0)) -> list[dict]:
        if kind not in {"code", "scene", "image", "chat", "video"} or status is not None and status not in STATES:
            raise HTTPException(422, "Неизвестный вид задачи или состояние")
        if kind == "video":
            worker.video.project(project_id)
            if unassigned:
                raise HTTPException(404, "Проект не найден")
        if unassigned:
            clause, parameters = "project_id IS NULL", ()
        elif project_id:
            clause, parameters = "project_id=?", (project_id,)
        else:
            clause, parameters = "1=1", ()
        with worker.store.connection() as db:
            rows = db.execute(
                "SELECT id,request,status,created,project_id,kind,chat_id,archived FROM tasks "
                f"WHERE {clause} AND kind=? AND (? IS NULL OR status=?) AND archived=? "
                "ORDER BY created DESC, rowid DESC LIMIT ? OFFSET ?",
                (*parameters, kind, status, status, archived, limit, offset)).fetchall()
            result = []
            for row in rows:
                event = db.execute(GPU_WAIT_SQL, (row["id"],)).fetchone() if row["status"] == "running" else None
                stage = json.loads(event[0]).get("stage") if event else None
                item = {**dict(row), "ui_status": public_status(row["status"], stage)}
                if kind == "scene":
                    item["model_version"] = scene_version(db, row["id"])
                    item["sale_restriction"] = worker.media.sale_restriction(row["id"])
                result.append(item)
            return result

    @app.get("/tasks/{task_id}", dependencies=[Depends(authorize)])
    def get_task(task_id: str, project_id: str | None = None) -> dict:
        try:
            task = worker.store.task(task_id)
        except KeyError as error:
            raise HTTPException(404, "Задача не найдена") from error
        if task["kind"] == "video":
            worker.video.require_scope(task, project_id)
            video = worker.video.status(task)
            if task["status"] == "queued":
                task["queue"] = worker.queue_status(task)
            return {**task, "ui_status": public_status(task["status"], video["stage"]), "video": video}
        if task["status"] == "queued":
            task["queue"] = worker.queue_status(task)
        with worker.store.connection() as db:
            latest = db.execute("SELECT timestamp FROM events WHERE task_id=? ORDER BY sequence DESC LIMIT 1",
                                (task_id,)).fetchone()
            plan = db.execute("SELECT result FROM actions WHERE task_id=? AND status='finished' "
                              "AND json_extract(payload,'$.stage')='plan' ORDER BY rowid DESC LIMIT 1",
                              (task_id,)).fetchone()
            task["last_activity"] = latest["timestamp"] if latest else task["created"]
            task["plan"] = json.loads(plan["result"]).get("plan", "")[:10000] if plan else None
            active = db.execute("""SELECT payload, (SELECT timestamp FROM events
                WHERE events.task_id=actions.task_id AND component='action'
                AND json_extract(events.payload,'$.action_id')=actions.id ORDER BY sequence LIMIT 1) AS started
                FROM actions WHERE task_id=? AND status='running' ORDER BY rowid DESC LIMIT 1""",
                (task_id,)).fetchone()
        action = json.loads(active["payload"]) if active and task["status"] in {
            "running", "awaiting_approval", "cancel_requested"} else None
        stage = ({key: action[key] for key in ("stage", "step", "tool", "role") if key in action}
                 if action else None)
        if task["status"] == "running":
            with worker.store.connection() as db:
                wait = db.execute(GPU_WAIT_SQL, (task_id,)).fetchone()
            wait = json.loads(wait[0]) if wait else {}
            if not stage and wait.get("stage") == "gpu_wait":
                stage = wait
        task["ui_status"] = public_status(task["status"], (stage or {}).get("stage"))
        if active and stage is not None:
            task["action_started"] = active["started"]
        if task["status"] in {"error", "failed"}:
            detail = worker.media.latest(task_id, "error")
            task["error_type"] = detail.get("type") if detail else None
        if task["kind"] != "code":
            media_stage = worker.media.latest(task_id, "stage") if task["status"] in {
                "running", "cancel_requested", "awaiting_approval", "failed"} else None
            task["ui_status"] = public_status(task["status"], (media_stage or {}).get("stage"))
            progress = worker.media.latest(task_id, "comfy_progress") if media_stage else None
            if task["kind"] == "image" and task["ui_status"] == "running":
                task["eta"] = frame_time(worker.store, task_id)
            return {**task, "approvals": [], "current_action": media_stage, "report": None,
                    "media_result": (worker.media.scene_result(task) if task["kind"] == "scene"
                                     else worker.media.image_result(task_id) if task["kind"] == "image"
                                     else worker.media.result(task_id)), "progress": progress,
                    "series": worker.media.series(task_id),
                    "art_review": worker.media.latest(task_id, "art_review") if task["kind"] == "image" else None,
                    "media_save": worker.media.latest(task_id, "media_save"),
                    "image_failure": worker.media.latest(task_id, "image_failure") if task["kind"] == "image" and task["status"] != "done" else None,
                    "can_retry_save": task["kind"] == "image" and task["status"] != "done" and worker.media.can_retry_image(task_id),
                    "scene_status": worker.media.scene_status(task_id) if task["kind"] == "scene" else None,
                    "backend_cancellation": worker.media.latest(task_id, "comfy_cancel")}
        root = worker.data_dir / "projects" / task_id
        report = None
        if root.is_dir():
            try:
                with Workspace(root).open_file("REPORT.md") as stream:
                    report = stream.read(256_000)
            except (ToolError, OSError, UnicodeError):
                pass
        return {**task, "approvals": worker.approvals(task_id), "current_action": stage,
                "report": report, "sprint": worker.media.latest(task_id, "coding_sprint")}

    @app.post("/tasks/{task_id}/sprint-resume", dependencies=[Depends(authorize)])
    def resume_sprint(task_id: str, body: dict | None = None):
        detail = worker.media.latest(task_id, "coding_sprint")
        if not detail:
            raise HTTPException(409, "Нет остановленного спринта.")
        note = (body or {}).get("evidence", "")
        if not isinstance(note, str) or len(note) > 2000:
            raise HTTPException(422, "Диагностика должна быть текстом до 2000 символов.")
        with worker.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            result = db.execute("""UPDATE tasks SET status='queued',owner_pid=NULL,owner_start=NULL
                WHERE id=? AND kind='code' AND (status IN ('interrupted','cancelled')
                    OR (status='failed' AND ?='blocked'))""", (task_id, detail["phase"]))
            if not result.rowcount:
                raise HTTPException(409, "Задача уже запущена.")
            if note.strip():
                worker.store._event(db, task_id, "coding_sprint", {**detail, "resume_evidence":note.strip()})
            worker.store._event(db, task_id, "state", {"status":"queued", "resume":True})
        worker.wake.set()
        return {"ok":True}

    @app.get("/tasks/{task_id}/changes", dependencies=[Depends(authorize)])
    def task_changes(task_id: str) -> dict:
        try:
            task = worker.store.task(task_id)
        except KeyError as error:
            raise HTTPException(404, "Задача не найдена") from error
        git_dir = worker.data_dir / "runs" / task_id / "snapshots.git"
        empty = {"diff": "", "report": None}
        if task["kind"] == "code":
            sprint = worker.media.latest(task_id, "coding_sprint")
            if sprint and sprint["phase"] == "verified" and task["status"] == "done":
                root = worker.data_dir / "runs" / task_id / "sprint"
                try:
                    with Workspace(root, create=False).open_file("integrated.diff") as stream:
                        diff = stream.read(256_000)
                except (OSError, ToolError, UnicodeError) as error:
                    raise HTTPException(409, "Дифф спринта пока недоступен") from error
                report = ["Рабочая копия: " + sprint["checkpoint"], "Проверки:"]
                report.extend(item["command"] + "\n" + item["evidence"] for item in sprint["integration"])
                return {"diff": diff, "report": "\n".join(report)}
        if task["kind"] != "code" or not git_dir.is_dir():
            return empty
        # Команды читают только Git-объекты задачи. Живая папка проекта не нужна.
        snapshots = Snapshots(Workspace(worker.data_dir / "projects"), git_dir)
        try:
            return snapshots.panel_result()
        except (OSError, ToolError, subprocess.TimeoutExpired) as error:
            raise HTTPException(409, "Снимок задачи пока недоступен") from error

    @app.get("/tasks/{task_id}/events", dependencies=[Depends(authorize)])
    async def events(task_id: str, request: Request, after: int = 0, project_id: str | None = None):
        try:
            task = worker.store.task(task_id)
        except KeyError as error:
            raise HTTPException(404, "Задача не найдена") from error
        if task["kind"] == "video":
            worker.video.require_scope(task, project_id)

        async def stream():
            # T19.6: база читается сразу после записи этим процессом (счётчик в памяти, проверка
            # раз в 50 мс) и не реже раза в 0.5 с — для записей других процессов, как раньше.
            # Накопившиеся события уходят страницами по 100 одним блоком, без паузы между страницами.
            cursor, seen, last_read = max(after, 0), None, 0.0
            while not worker.stop_event.is_set() and not await request.is_disconnected():
                tick = worker.store.change_tick()
                if tick != seen or time.monotonic() - last_read >= SSE_FALLBACK_S:
                    seen, last_read = tick, time.monotonic()
                    rows = worker.store.events(task_id, after=cursor, limit=SSE_PAGE)
                    if rows:
                        cursor = rows[-1]["sequence"]
                        yield "".join(f"id: {row['sequence']}\nevent: update\n"
                                      f"data: {json.dumps(row, ensure_ascii=False)}\n\n" for row in rows)
                        if len(rows) == SSE_PAGE:
                            seen = None  # следующая страница — сразу
                            continue
                await asyncio.sleep(SSE_TICK_S)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store"})

    @app.get("/tasks/{task_id}/journal", dependencies=[Depends(authorize)])
    def journal(task_id: str, after: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=100),
                project_id: str | None = None):
        try:
            task = worker.store.task(task_id)
        except KeyError as error:
            raise HTTPException(404, "Задача не найдена") from error
        if task["kind"] == "video":
            worker.video.require_scope(task, project_id)
        return worker.store.events(task_id, after=after, limit=limit)

    @app.post("/tasks/{task_id}/approve", dependencies=[Depends(authorize)])
    def approve(task_id: str, decision: ApprovalDecision) -> dict:
        try:
            if not worker.decide(task_id, decision):
                raise HTTPException(404, "Подтверждение не найдено")
        except ApprovalStale as error:
            raise HTTPException(409, str(error)) from error
        return {"ok": True}

    @app.post("/tasks/{task_id}/cancel", dependencies=[Depends(authorize)])
    def cancel(task_id: str, project_id: str | None = None) -> dict:
        try:
            task = worker.store.task(task_id)
            if task["kind"] == "video":
                worker.video.require_scope(task, project_id)
            worker.cancel(task_id)
        except KeyError as error:
            raise HTTPException(404, "Задача не найдена") from error
        return {"ok": True}

    def project_sync(project_id: str):
        from ..projects.project_sync import ProjectSync
        project = projects.show(project_id)
        if project["mode_sync"] != "mirror":
            raise HTTPException(400, "Для direct синхронизация не нужна")
        with worker.store.connection() as db:
            busy = db.execute("SELECT 1 FROM tasks WHERE project_id=? AND status IN "
                              "('running','awaiting_approval','pause_requested','cancel_requested')", (project_id,)).fetchone()
        if busy:
            raise HTTPException(409, "Дождитесь завершения активной задачи")
        source = to_wsl_path(project["windows_path"], repo_root=router.cfg.root,
                             data_dir=worker.data_dir)
        if not project_directory_available(source) or not project_directory_available(Path(project["wsl_path"])):
            raise ProjectPathMissing()
        return ProjectSync(source, project["wsl_path"],
                           worker.data_dir / "projects" / project_id,
                           router.cfg.projects.max_sync_file_mb)

    @app.get("/projects/{project_id}/changes", dependencies=[Depends(authorize)])
    def changes(project_id: str) -> dict:
        try:
            return project_sync(project_id).plan()
        except ProjectPathMissing:
            raise
        except (FileNotFoundError, NotADirectoryError) as error:
            raise ProjectPathMissing() from error
        except KeyError as error:
            raise HTTPException(404, "Проект не найден") from error
        except (ValueError, RuntimeError) as error:
            raise HTTPException(400, str(error)) from error
        except OSError as error:
            raise HTTPException(409, "Не удалось прочитать папки проекта") from error

    @app.post("/projects/{project_id}/changes", dependencies=[Depends(authorize)])
    def apply_changes(project_id: str, decision: SyncDecision) -> dict:
        try:
            with PANEL_PROJECT_LOCK:
                return project_sync(project_id).sync_out(decision.digest, lambda _: decision.approved)
        except ProjectPathMissing:
            raise
        except (FileNotFoundError, NotADirectoryError) as error:
            raise ProjectPathMissing() from error
        except KeyError as error:
            raise HTTPException(404, "Проект не найден") from error
        except (ValueError, RuntimeError) as error:
            raise HTTPException(400, str(error)) from error
        except OSError as error:
            raise HTTPException(409, "Не удалось выполнить перенос проекта") from error

    @app.get("/projects/{project_id}/files", dependencies=[Depends(authorize)])
    def project_files(project_id: str, path: str = "") -> dict:
        try:
            root = projects.workspace_path(projects.show(project_id))
            workspace = Workspace(root)
            target = workspace.resolve(path or ".")
            if target.is_dir():
                entries = []
                for name, _, _ in sorted(workspace.scan_dir(path or ".")):
                    try:
                        workspace.resolve("/".join(filter(None, [path, name])))
                    except ToolError:
                        continue
                    entries.append(name)
                return {"path": path, "entries": entries}
            with workspace.open_file(path) as stream:
                content = stream.read(256_001)
            if len(content) > 256_000:
                raise ValueError("Файл слишком велик для просмотра")
            return {"path": path, "content": content}
        except ProjectPathMissing:
            raise
        except KeyError as error:
            raise HTTPException(404, "Проект не найден") from error
        except (ValueError, ToolError, OSError, UnicodeError) as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/evals", dependencies=[Depends(authorize)])
    def evals() -> list[dict]:
        results = router.cfg.root / "evals" / "results"
        output = []
        for path in sorted(results.glob("*.json"), reverse=True)[:20]:
            try:
                output.append({"name": path.name, "result": json.loads(path.read_text(encoding="utf-8"))})
            except (OSError, ValueError):
                continue
        return output
