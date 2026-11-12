"""Локальный API и последовательный воркер задач Agent-OS."""

from __future__ import annotations

import asyncio
import difflib
import hmac
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from .engine import HANDLED_ERRORS, TaskService
from .paths import ProjectPathError, to_windows_path, to_wsl_path
from .project import ProjectRegistry
from .state import Store
from .tools import Workspace
from .tools.base import ToolError


class NewTask(BaseModel):
    request: str = Field(min_length=1, max_length=20000)
    criteria: str = Field(default="", max_length=4000)
    mode: str = Field(default="confidential", pattern="^(confidential|open)$")
    role: str = Field(default="coder", pattern="^(fast|coder|heavy)$")
    verify: str = Field(default="auto", max_length=500)
    project_id: str | None = None


class NewProject(BaseModel):
    path: str = Field(min_length=3, max_length=1000)
    name: str = Field(min_length=1, max_length=100)
    mode: str = Field(default="mirror", pattern="^(mirror|direct)$")
    template: str = Field(default="empty", pattern="^(empty|python|node)$")


class ApprovalDecision(BaseModel):
    approval_id: str
    approved: bool


class SyncDecision(BaseModel):
    digest: str
    approved: bool


class _Approval:
    def __init__(self, name: str, arguments: dict):
        self.id = uuid.uuid4().hex
        self.name = name
        self.arguments = arguments
        self.answer: bool | None = None
        self.ready = threading.Event()


class PanelWorker:
    """Один поток исполнения; подтверждения и отмена приходят через API."""

    def __init__(self, router, data_dir: Path):
        self.router = router
        self.data_dir = data_dir
        self.store = Store(data_dir / "state.sqlite")
        self.projects = ProjectRegistry(self.store, data_dir, router.cfg)
        self.pending: dict[str, _Approval] = {}
        self.cancel_events: dict[str, threading.Event] = {}
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        with self.store.connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS panel_jobs(
                task_id TEXT PRIMARY KEY REFERENCES tasks(id),
                role TEXT NOT NULL, verify TEXT NOT NULL)""")

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.store.recover(panel_only=True)
        with self.store.connection() as db:
            rows = db.execute("""SELECT id FROM tasks WHERE status='interrupted'
                AND id IN (SELECT task_id FROM panel_jobs)
                AND NOT EXISTS (SELECT 1 FROM actions WHERE task_id=tasks.id AND status='unknown')""").fetchall()
        for row in rows:
            self.store.transition(row["id"], "queued")
        self.thread = threading.Thread(target=self._loop, daemon=True, name="agentos-panel-worker")
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        self.wake.set()
        with self.lock:
            for approval in self.pending.values():
                approval.answer = False
                approval.ready.set()
        if self.thread:
            self.thread.join(timeout=2)

    def add(self, task: NewTask) -> str:
        project = self.projects.show(task.project_id) if task.project_id else None
        if project and project["archived"]:
            raise ValueError("Архивный проект недоступен")
        task_id = self.store.create(task.request, task.criteria, project_id=task.project_id)
        if not project:
            workspace = self.data_dir / "projects" / task_id
            workspace.mkdir(parents=True, exist_ok=True)
            (workspace / ".agentos-project.yaml").write_text(
                f"mode: {task.mode}\n", encoding="utf-8", newline="\n")
        with self.store.connection() as db:
            db.execute("INSERT INTO panel_jobs VALUES(?,?,?)", (task_id, task.role, task.verify))
        self.wake.set()
        return task_id

    def approvals(self, task_id: str) -> list[dict]:
        with self.lock:
            return [{"approval_id": item.id, "name": item.name, "arguments": item.arguments}
                    for key, item in self.pending.items() if key == task_id]

    def decide(self, task_id: str, decision: ApprovalDecision) -> bool:
        with self.lock:
            approval = self.pending.get(task_id)
            if not approval or approval.id != decision.approval_id:
                return False
            approval.answer = decision.approved
            approval.ready.set()
            return True

    def cancel(self, task_id: str) -> None:
        task = self.store.task(task_id)
        if task["status"] in {"queued", "interrupted"}:
            self.store.transition(task_id, "cancelled")
        elif task["status"] in {"running", "awaiting_approval"}:
            self.cancel_events.setdefault(task_id, threading.Event()).set()
            self.store.transition(task_id, "cancel_requested")
        with self.lock:
            approval = self.pending.get(task_id)
            if approval:
                approval.answer = False
                approval.ready.set()

    def _confirm(self, task_id: str, name: str, arguments: dict) -> bool:
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except ValueError:
                arguments = {"raw": arguments}
        arguments = dict(arguments)
        if name in {"write_file", "edit_file"}:
            arguments["preview_diff"] = self._preview_diff(task_id, name, arguments)
        approval = _Approval(name, arguments)
        with self.lock:
            self.pending[task_id] = approval
        self.store.transition(task_id, "awaiting_approval")
        with self.store.connection() as db:
            self.store._event(db, task_id, "approval", {"id": approval.id, "name": name})
        while not approval.ready.wait(0.5):
            if self.stop_event.is_set() or self.cancel_events[task_id].is_set():
                break
        with self.lock:
            self.pending.pop(task_id, None)
        if self.store.task(task_id)["status"] == "awaiting_approval":
            self.store.transition(task_id, "running")
        return approval.answer is True and not self.cancel_events[task_id].is_set()

    def _preview_diff(self, task_id: str, name: str, arguments: dict) -> str:
        try:
            project_id = self.store.task(task_id)["project_id"]
            root = self.projects.show(project_id)["wsl_path"] if project_id else self.data_dir / "projects" / task_id
            target = Workspace(root).resolve(arguments["path"])
            old = target.read_text(encoding="utf-8") if target.is_file() else ""
            if name == "write_file":
                new = arguments["content"]
            else:
                old_text = arguments["old"]
                if old.count(old_text) != 1 and not arguments.get("replace_all"):
                    return "Фрагмент для замены не найден однозначно"
                new = old.replace(old_text, arguments["new"],
                                  -1 if arguments.get("replace_all") else 1)
            diff = difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                        fromfile="до/" + arguments["path"],
                                        tofile="после/" + arguments["path"])
            return "".join(diff)[:12_000]
        except (KeyError, OSError, ToolError, UnicodeError) as error:
            return f"Предпросмотр недоступен: {type(error).__name__}"

    def _loop(self) -> None:
        while not self.stop_event.is_set():
            row = self.store.claim_next(panel_only=True)
            if row is None:
                self.wake.wait(0.5)
                self.wake.clear()
                continue
            task_id = row["id"]
            with self.store.connection() as db:
                job = db.execute("SELECT * FROM panel_jobs WHERE task_id=?", (task_id,)).fetchone()
            if job is None:
                self.store.transition(task_id, "interrupted")
                continue
            cancel = self.cancel_events.setdefault(task_id, threading.Event())
            if cancel.is_set():
                self.store.transition(task_id, "cancelled")
                continue
            try:
                service = TaskService(self.router, self.data_dir)
                service.run(resume=task_id, role=job["role"], verify=job["verify"],
                            workspace=(None if row["project_id"] else self.data_dir / "projects" / task_id),
                            confirm=lambda name, args, task_id=task_id: self._confirm(task_id, name, args),
                            autonomy="ask-risky", cancel_event=cancel,
                            interrupt_event=self.stop_event)
            except HANDLED_ERRORS as error:
                with self.store.connection() as db:
                    self.store._event(db, task_id, "error", {"type": type(error).__name__})
                self.store.transition(task_id, "error")
            finally:
                unexpected = sys.exception()
                if isinstance(unexpected, Exception) and self.store.task(task_id)["status"] == "running":
                    with self.store.connection() as db:
                        self.store._event(db, task_id, "error", {"type": type(unexpected).__name__})
                    self.store.transition(task_id, "error")
                self.cancel_events.pop(task_id, None)


def create_app(router, data_dir: str | Path, token: str | None = None,
               allowed_hosts: tuple[str, ...] = ("127.0.0.1", "localhost")) -> FastAPI:
    """Создать API, доступный только с токеном владельца."""
    secret = token or os.environ.get("AGENTOS_PANEL_TOKEN", "")
    if not secret:
        raise ValueError("Задайте AGENTOS_PANEL_TOKEN в .env")
    worker = PanelWorker(router, Path(data_dir).expanduser().resolve())
    projects = ProjectRegistry(worker.store, worker.data_dir, router.cfg)
    app = FastAPI(title="Agent-OS")
    app.state.worker = worker

    @app.middleware("http")
    async def local_origin(request: Request, call_next):
        host = request.headers.get("host", "").casefold()
        valid_host = any(re.fullmatch(re.escape(name) + r"(?::[0-9]{1,5})?", host)
                         for name in allowed_hosts)
        if not valid_host:
            return JSONResponse({"detail": "Недопустимый Host"}, status_code=400)
        origin = request.headers.get("origin")
        if origin:
            parsed = urlsplit(origin)
            if parsed.scheme != "http" or parsed.netloc.casefold() != host or parsed.path:
                return JSONResponse({"detail": "Чужой Origin"}, status_code=403)
        return await call_next(request)

    def authorize(authorization: str | None = Header(default=None)) -> None:
        value = authorization or ""
        if not value.startswith("Bearer ") or not hmac.compare_digest(value[7:], secret):
            raise HTTPException(401, "Нужен токен панели")

    @app.on_event("startup")
    def startup() -> None:
        worker.start()

    @app.on_event("shutdown")
    def shutdown() -> None:
        worker.stop()

    @app.get("/", response_class=HTMLResponse)
    def page() -> str:
        return (Path(__file__).parent / "panel.html").read_text(encoding="utf-8")

    @app.get("/projects", dependencies=[Depends(authorize)])
    def list_projects() -> list[dict]:
        with worker.store.connection() as db:
            counts = {row["project_id"]: row["count"] for row in db.execute(
                "SELECT project_id,COUNT(*) AS count FROM tasks WHERE status IN "
                "('queued','running','awaiting_approval','cancel_requested') GROUP BY project_id")}
        return [{**row, "active_tasks": counts.get(row["id"], 0)} for row in projects.list()]

    @app.get("/status", dependencies=[Depends(authorize)])
    def backend_status() -> dict:
        """Проверить только локальную Ollama коротким запросом без модели."""
        base = router.cfg.ollama.base_url
        if urlsplit(base).hostname not in {"localhost", "127.0.0.1"}:
            return {"backend": "ok", "ollama": "не проверена: адрес не локальный"}
        try:
            response = httpx.get(base.rstrip("/") + "/api/tags", timeout=2)
            response.raise_for_status()
        except (httpx.HTTPError, ValueError):
            return {"backend": "ok", "ollama": "недоступна"}
        return {"backend": "ok", "ollama": "доступна"}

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
            return {"path": to_windows_path(folder), "wsl_path": str(folder),
                    "exists": folder.is_dir(), "allowed": allowed,
                    "root": to_windows_path(parent),
                    "allow_command": "agentos project allow " + shlex.quote(to_windows_path(parent))}
        except (ProjectPathError, OSError) as error:
            raise HTTPException(400, str(error)) from error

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
        script = ("Add-Type -AssemblyName System.Windows.Forms; "
                  "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
                  "if ($d.ShowDialog() -eq 'OK') { [Console]::Write($d.SelectedPath) }")
        try:
            result = subprocess.run(["powershell.exe", "-NoProfile", "-Command", script],
                                    capture_output=True, text=True, timeout=120, check=False)
        except (FileNotFoundError, subprocess.TimeoutExpired) as error:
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
        try:
            return {"id": worker.add(task)}
        except KeyError as error:
            raise HTTPException(404, "Проект не найден") from error
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/tasks", dependencies=[Depends(authorize)])
    def list_tasks(project_id: str | None = None, unassigned: bool = False) -> list[dict]:
        if unassigned:
            clause, parameters = "project_id IS NULL", ()
        elif project_id:
            clause, parameters = "project_id=?", (project_id,)
        else:
            clause, parameters = "1=1", ()
        with worker.store.connection() as db:
            return [dict(row) for row in db.execute(
                "SELECT id,request,status,created,project_id FROM tasks "
                f"WHERE {clause} ORDER BY created DESC, rowid DESC LIMIT 100",
                parameters)]

    @app.get("/tasks/{task_id}", dependencies=[Depends(authorize)])
    def get_task(task_id: str) -> dict:
        try:
            task = worker.store.task(task_id)
        except KeyError as error:
            raise HTTPException(404, "Задача не найдена") from error
        with worker.store.connection() as db:
            active = db.execute("SELECT payload FROM actions WHERE task_id=? AND status='running' "
                                "ORDER BY rowid DESC LIMIT 1", (task_id,)).fetchone()
        action = json.loads(active["payload"]) if active else None
        stage = ({key: action[key] for key in ("stage", "step", "tool") if key in action}
                 if action else None)
        root = (Path(projects.show(task["project_id"])["wsl_path"])
                if task["project_id"] else worker.data_dir / "projects" / task_id)
        report = None
        if root.is_dir():
            try:
                with Workspace(root).open_file("REPORT.md") as stream:
                    report = stream.read(256_001)
            except (FileNotFoundError, ToolError, OSError):
                pass
        return {**task, "approvals": worker.approvals(task_id), "current_action": stage,
                "report": report}

    @app.get("/tasks/{task_id}/events", dependencies=[Depends(authorize)])
    async def events(task_id: str, request: Request, after: int = 0):
        try:
            worker.store.task(task_id)
        except KeyError as error:
            raise HTTPException(404, "Задача не найдена") from error

        async def stream():
            cursor = after
            while not await request.is_disconnected():
                rows = worker.store.events(task_id, after=cursor)
                for row in rows:
                    cursor = row["sequence"]
                    yield f"id: {cursor}\nevent: update\ndata: {json.dumps(row, ensure_ascii=False)}\n\n"
                await asyncio.sleep(0.5)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store"})

    @app.post("/tasks/{task_id}/approve", dependencies=[Depends(authorize)])
    def approve(task_id: str, decision: ApprovalDecision) -> dict:
        if not worker.decide(task_id, decision):
            raise HTTPException(404, "Подтверждение не найдено")
        return {"ok": True}

    @app.post("/tasks/{task_id}/cancel", dependencies=[Depends(authorize)])
    def cancel(task_id: str) -> dict:
        try:
            worker.cancel(task_id)
        except KeyError as error:
            raise HTTPException(404, "Задача не найдена") from error
        return {"ok": True}

    def project_sync(project_id: str):
        from .project_sync import ProjectSync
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
        return ProjectSync(source, project["wsl_path"],
                           worker.data_dir / "projects" / project_id,
                           router.cfg.projects.max_sync_file_mb)

    @app.get("/projects/{project_id}/changes", dependencies=[Depends(authorize)])
    def changes(project_id: str) -> dict:
        try:
            return project_sync(project_id).plan()
        except KeyError as error:
            raise HTTPException(404, "Проект не найден") from error
        except (ValueError, RuntimeError) as error:
            raise HTTPException(400, str(error)) from error

    @app.post("/projects/{project_id}/changes", dependencies=[Depends(authorize)])
    def apply_changes(project_id: str, decision: SyncDecision) -> dict:
        try:
            return project_sync(project_id).sync_out(decision.digest,
                                                       lambda _: decision.approved)
        except KeyError as error:
            raise HTTPException(404, "Проект не найден") from error
        except (ValueError, RuntimeError) as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/projects/{project_id}/files", dependencies=[Depends(authorize)])
    def project_files(project_id: str, path: str = "") -> dict:
        try:
            root = Path(projects.show(project_id)["wsl_path"])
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

    return app
