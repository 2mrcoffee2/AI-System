"""Локальный API и последовательный воркер задач Agent-OS."""

from __future__ import annotations

import asyncio
import difflib
import gzip
import hashlib
import hmac
import json
import os
import re
import shlex
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    Response,
    StreamingResponse,
)
from pydantic import BaseModel, Field

from ..agent import coding_sprint
from ..agent.engine import HANDLED_ERRORS, ApprovalPending, TaskService
from ..core import stacks
from ..core.conversations import History, fingerprint
from ..core.gpu import GpuCoordinator
from ..core.paths import (
    ProjectPathError,
    ProjectPathMissing,
    project_directory_available,
    to_windows_path,
    to_wsl_path,
)
from ..core.state import STATES, Store, gpu_group, pick_candidate
from ..core.task_view import GPU_WAIT_SQL, frame_time, public_status
from ..core.unity import resolve as unity_references
from ..projects.project import ProjectRegistry
from ..studios.image.art_review import ArtReviewDenied, ArtReviewUnavailable
from ..studios.image.comfyui import ImageModeError
from ..studios.scene.model_versions import details as scene_version
from ..studios.scene.model_versions import reserve as reserve_scene_version
from ..tools import Snapshots, Workspace
from ..tools.base import ToolError
from ..tools.sandbox import image_for_stack
from .media_common import MediaSaveError, installed_roles, local_ollama
from .model_planner import ModelPlanner
from .panel_history import history_routes
from .panel_media import PanelMedia, media_routes
from .panel_system import system_routes
from .panel_video import PanelVideo, video_routes
from .project_admin import PANEL_PROJECT_LOCK, ProjectAdmin, ProjectConflict
from .research_panel import PanelResearch, research_routes

STATIC_DIR = Path(__file__).with_name("static")
STATIC_TYPES = {"css": "text/css; charset=utf-8", "js": "text/javascript; charset=utf-8",
                "txt": "text/plain; charset=utf-8", "woff2": "font/woff2"}
STATIC_NAME = re.compile(r"(?:vendor/)?[a-z0-9][a-z0-9_-]*(?:\.[a-z0-9_-]+)*\.(css|js|txt|woff2)")
# Страница не загружает ничего внешнего; встроенные скрипты и стили запрещены.
# MP4 приходит запросом с токеном и показывается из Blob.
PAGE_POLICY = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob:; "
               "media-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
               "form-action 'none'; frame-ancestors 'none'")


APPROVAL_MAX_AGE_S = 24 * 3600
SSE_PAGE, SSE_TICK_S, SSE_FALLBACK_S = 100, 0.05, 0.5
GZIP_MIN_BYTES = 1024
_STATIC_CACHE: dict[str, tuple[tuple[int, int], str, bytes, bytes]] = {}


def _static_entry(path: Path) -> tuple[str, bytes, bytes]:
    """Содержимое, ETag и gzip файла панели; пересчёт только при смене размера или mtime."""
    stat = path.stat()
    key = (stat.st_mtime_ns, stat.st_size)
    cached = _STATIC_CACHE.get(str(path))
    if cached is None or cached[0] != key:
        raw = path.read_bytes()
        etag = '"' + hashlib.sha256(raw).hexdigest()[:32] + '"'
        cached = (key, etag, raw, gzip.compress(raw, 6, mtime=0))
        _STATIC_CACHE[str(path)] = cached
    return cached[1], cached[2], cached[3]


def static_response(request: Request, path: Path, media_type: str, headers: dict[str, str], entry=None) -> Response:
    """T19.6: ETag и If-None-Match (304) плюс gzip, если клиент его принимает. Cache-Control: no-cache
    остаётся: браузер каждый раз сверяется с сервером, но тело получает только после изменения файла."""
    etag, raw, packed = entry or _static_entry(path)
    headers = {**headers, "ETag": etag, "Vary": "Accept-Encoding"}
    if etag in {item.strip() for item in request.headers.get("if-none-match", "").split(",")}:
        return Response(status_code=304, headers=headers)
    accepts = "gzip" in request.headers.get("accept-encoding", "").lower()
    if accepts and len(raw) >= GZIP_MIN_BYTES:
        return Response(packed, media_type=media_type, headers={**headers, "Content-Encoding": "gzip"})
    return Response(raw, media_type=media_type, headers=headers)


STALE_MESSAGES = {
    "age": "Запрос ждал больше 24 часов. Задача запросит подтверждение заново.",
    "files_changed": "Файлы проекта изменились после запроса. Задача запросит подтверждение заново.",
}


class ApprovalStale(Exception):
    """Разрешение устарело: прошло больше суток или файлы рабочей папки изменились."""

    def __init__(self, reason: str):
        super().__init__(STALE_MESSAGES.get(reason, reason))
        self.reason = reason


def age_seconds(created: str) -> float:
    """Возраст записи по ISO-времени; время без зоны считается UTC."""
    moment = datetime.fromisoformat(created)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return max(0.0, (datetime.now(UTC) - moment).total_seconds())


def tree_revision(root: Path, limit: int = 20_000) -> str:
    """Отпечаток дерева по путям, размерам и времени изменения (без чтения содержимого)."""
    digest = hashlib.sha256()
    count = 0
    for directory, folders, files in os.walk(root):
        folders[:] = sorted(name for name in folders if name != ".git")
        for name in sorted(files):
            path = Path(directory) / name
            try:
                info = path.lstat()
            except OSError:
                continue
            digest.update(f"{path.relative_to(root)}\0{info.st_size}\0{info.st_mtime_ns}\n".encode())
            count += 1
            if count >= limit:
                return digest.hexdigest()
    return digest.hexdigest()


class NewTask(BaseModel):
    request: str = Field(min_length=1, max_length=20000)
    criteria: str = Field(default="", max_length=4000)
    mode: str = Field(default="confidential", pattern="^(confidential|open)$")
    role: str = Field(default="coder", pattern="^(fast|coder|heavy)$")
    verify: str = Field(default="auto", max_length=500)
    project_id: str | None = None
    # Допустимые значения проверяет реестр стеков в PanelWorker.add (понятный текст ошибки).
    stack: str = Field(default="python", min_length=1, max_length=40)
    # Только для стека unity: версия редактора, под которую пишутся скрипты (например 2022.3 или 2022.3.20f1).
    unity_version: str | None = Field(default=None, pattern=r"^\d{4}\.\d{1,2}(?:\.\d{1,3}[abfp]\d{1,3})?$")
    max_steps: int = Field(default=24, ge=1, le=100)
    timeout_s: int = Field(default=28800, ge=10, le=604800)
    autonomy: str = Field(default="autonomous-in-sandbox", pattern="^(ask-always|ask-risky|autonomous-in-sandbox)$")
    chat_id: str | None = None
    repository: str | None = Field(default=None, max_length=1000)


class NewProject(BaseModel):
    path: str = Field(min_length=3, max_length=1000)
    name: str = Field(min_length=1, max_length=100)
    mode: str = Field(default="mirror", pattern="^(mirror|direct)$")
    # Шаблон проверяет ProjectRegistry.add по реестру стеков.
    template: str = Field(default="empty", min_length=1, max_length=40)


class ProjectEdit(BaseModel):
    model_config = {"extra": "forbid"}
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=4000)
    stack: str = "python"
    preset: str = ""
    mode_sync: Literal["mirror", "direct"]
    privacy: Literal["confidential", "open"]
    confirm_open: bool = False
    confirm_sync: bool = False


class ProjectDeletion(BaseModel):
    name: str
    detach: bool = False


class ApprovalDecision(BaseModel):
    approval_id: str
    approved: bool


class SyncDecision(BaseModel):
    digest: str
    approved: bool


class PanelWorker:
    """Один поток исполнения; подтверждения и отмена приходят через API."""

    def __init__(self, router, data_dir: Path, image_providers=None):
        self.router = router
        self.data_dir = data_dir
        self.store = Store(data_dir / "state.sqlite")
        self.projects = ProjectRegistry(self.store, data_dir, router.cfg)
        self.cancel_events: dict[str, threading.Event] = {}
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.trash_thread: threading.Thread | None = None
        if image_providers is None and router.cfg.comfyui.enabled:
            from ..studios.image.comfyui import ComfyUIProvider
            image_providers = {"comfyui": ComfyUIProvider(router.cfg.comfyui)}
        self.last_poll_at: str | None = None
        self.claim_error = False
        self.active_task_id: str | None = None
        self.gpu = GpuCoordinator(data_dir, router.cfg.ollama.base_url)
        self.last_group: str | None = None
        self.planner = ModelPlanner(router.cfg) if hasattr(router.cfg, "scheduling") else None
        self.media = PanelMedia(self, image_providers)
        self.video = PanelVideo(self)
        self.research = PanelResearch(self)

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.store.recover(panel_only=True)
        self.media.requeue_results()
        with self.store.connection() as db:
            rows = db.execute("""SELECT id FROM tasks WHERE status='interrupted' AND kind IN ('code','research')
                AND id IN (SELECT task_id FROM panel_jobs)
                AND NOT EXISTS (SELECT 1 FROM actions WHERE task_id=tasks.id AND status='unknown')""").fetchall()
        for row in rows:
            self.store.transition(row["id"], "queued")
        self.thread = threading.Thread(target=self._loop, daemon=True, name="agentos-panel-worker")
        self.thread.start()
        with suppress(sqlite3.Error):
            self.media.trash.purge()
        if not self.trash_thread or not self.trash_thread.is_alive():
            self.trash_thread = threading.Thread(target=self.media.trash.maintain, args=(self.stop_event,),
                                                 daemon=True, name="agentos-image-trash")
            self.trash_thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=2)
        if self.trash_thread:
            self.trash_thread.join(timeout=2)

    def add(self, task: NewTask) -> str:
        stacks.require(task.stack)
        project = self.projects.show(task.project_id) if task.project_id else None
        if project and project["archived"]:
            raise ValueError("Архивный проект недоступен")
        if project:
            self.projects.workspace_path(project)
        if self.router.cfg.sandbox.mode != "docker" or self.router.cfg.sandbox.allow_network:
            raise ValueError("Панель требует Docker-песочницу без сети")
        if task.role not in self.router.cfg.roles:
            raise ValueError("Роль отсутствует в конфигурации Ollama")
        options = task.model_dump()
        if task.repository:
            if not local_ollama(self.router):
                raise ValueError("Спринт использует локальную Ollama.")
            try:
                options["repository_snapshot"] = coding_sprint.source_snapshot(
                    self.router.cfg, self.data_dir, task.repository)
            except (ToolError, OSError, RuntimeError) as error:
                raise ValueError(str(error)) from error
        return self.enqueue(task.request, task.criteria, task.project_id, "code", options)

    def enqueue(self, request, criteria, project_id, kind, options, reference=None):
        return self.enqueue_many(project_id, kind, [(request, criteria, options, reference)])[0]

    def enqueue_many(self, project_id, kind, jobs, *, series=None):
        with PANEL_PROJECT_LOCK, self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if project_id and db.execute("SELECT 1 FROM projects WHERE id=? AND archived=1 UNION ALL "
                                         "SELECT 1 FROM project_audit WHERE project_id=? AND action='project_deleted'",
                                         (project_id, project_id)).fetchone():
                raise ValueError("Проект недоступен")
            if series is not None:
                previous = self.video.series.existing(db, series)
                if previous is not None:
                    return previous
                self.video.series.insert(db, series)
            ids = []
            for number, (request, criteria, options, reference) in enumerate(jobs, start=1):
                task_id = self._insert_job(db, request, criteria, project_id, kind, options, reference)
                ids.append(task_id)
                if series is not None:
                    db.execute("INSERT INTO video_attempts(task_id,series_id,item,attempt) VALUES(?,?,?,1)",
                               (task_id, series["id"], number))
        self.wake.set()
        return ids

    def _insert_job(self, db, request, criteria, project_id, kind, options, reference):
        task_id = self.store.insert_task(db, request, criteria, project_id, kind)
        if kind == "scene" and project_id and options.get("windows_path"):
            reserve_scene_version(db, task_id, project_id, request, options, reference)
        if options.get("chat_id"):
            History(self.store).attach(db, task_id, options["chat_id"], project_id, kind, request)
        if kind == "code" and project_id is None:
            workspace = self.data_dir / "projects" / task_id
            workspace.mkdir(parents=True, exist_ok=True)
            (workspace / ".agentos-project.yaml").write_text(
                f"mode: {options['mode']}\n", encoding="utf-8", newline="\n")
        if reference is not None:
            with self.media.workspace(task_id).open_file("reference.png", "xb") as stream:
                stream.write(reference)
        saved = {key: value for key, value in options.items() if key not in {"request", "criteria", "project_id"}}
        saved["has_reference"] = reference is not None
        db.execute("INSERT INTO panel_jobs(task_id,role,verify,options) VALUES(?,?,?,?)",
                   (task_id, options.get("role", "coder"), options.get("verify", "auto"),
                    json.dumps(saved)))
        return task_id

    def approvals(self, task_id: str) -> list[dict]:
        """Ожидающие действия с возрастом запроса и временем до обязательного повтора."""
        with self.store.connection() as db:
            rows = db.execute("SELECT * FROM approvals WHERE task_id=? AND status='pending' ORDER BY rowid",
                              (task_id,)).fetchall()
        result = []
        for row in rows:
            age = int(age_seconds(row["created"]))
            result.append({"approval_id": row["id"], "name": row["name"], "arguments": json.loads(row["arguments"]),
                           "created": row["created"], "age_s": age,
                           "reapprove_in_s": max(0, APPROVAL_MAX_AGE_S - age)})
        return result

    def counts(self) -> dict:
        """Число задач по активным состояниям во всех проектах."""
        with self.store.connection() as db:
            rows = db.execute("SELECT id,status FROM tasks WHERE archived=0 AND status IN "
                              "('queued','running','awaiting_approval','cancel_requested')").fetchall()
            counts: dict[str, int] = {}
            for row in rows:
                status = row["status"]
                if status == "running":
                    event = db.execute(GPU_WAIT_SQL, (row["id"],)).fetchone()
                    if event and json.loads(event[0]).get("stage") == "gpu_wait":
                        status = "blocked"
                counts[status] = counts.get(status, 0) + 1
            return counts

    def health(self) -> dict:
        alive = self.thread is not None and self.thread.is_alive()
        return {"alive": alive, "last_poll_at": self.last_poll_at,
                "state": ("stopped" if not alive else "stopping" if self.stop_event.is_set() else
                          "sqlite_retry" if self.claim_error else "busy" if self.active_task_id else "polling")}

    def queue_status(self, task: dict) -> dict:
        health = self.health()
        with self.store.connection() as db:
            if db.execute("SELECT 1 FROM panel_jobs WHERE task_id=?", (task["id"],)).fetchone() is None:
                return {"reason": "cli_queue", "blocker": None, "last_poll_at": None}
            blocker = db.execute("""SELECT id,status,project_id,kind FROM tasks
                WHERE id != ? AND ((project_id=? AND (status IN
                  ('running','awaiting_approval','cancel_requested','pause_requested') OR (status='queued' AND id IN
                   (SELECT task_id FROM approvals WHERE status IN ('approved','rejected','expired')))))
                  OR (id=? AND status IN ('running','cancel_requested','pause_requested')))
                ORDER BY (project_id=?) DESC, created,id LIMIT 1""",
                (task["id"], task["project_id"], self.active_task_id, task["project_id"])).fetchone()
        reason = health["state"]
        if blocker is not None:
            reason = "approval" if blocker["status"] == "awaiting_approval" else "active_task"
        if health["state"] in {"stopped", "stopping", "sqlite_retry"}:
            reason = health["state"]
        return {"reason": reason, "blocker": dict(blocker) if blocker else None,
                "last_poll_at": health["last_poll_at"]}

    def stale_reason(self, task_id: str, approval: dict) -> str | None:
        """Причина, по которой разрешение больше не относится к показанному действию."""
        if age_seconds(approval["created"]) > APPROVAL_MAX_AGE_S:
            return "age"
        expected = json.loads(approval["arguments"]).get("workspace_revision")
        if expected is not None and self._revision(task_id) != expected:
            return "files_changed"
        return None

    def decide(self, task_id: str, decision: ApprovalDecision) -> bool:
        """Принять решение; устаревшее разрешение не принимается, задача спросит заново.

        Отклонение принимается всегда. Разрешение старше 24 часов или выданное до
        изменения файлов рабочей папки помечается expired и поднимает ApprovalStale.
        """
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM approvals WHERE task_id=? AND id=? AND status='pending'",
                             (task_id, decision.approval_id)).fetchone()
        stale = self.stale_reason(task_id, dict(row)) if row and decision.approved else None
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            approval = db.execute("SELECT id FROM approvals WHERE task_id=? AND id=? AND status='pending'",
                                  (task_id, decision.approval_id)).fetchone()
            task = db.execute("SELECT status FROM tasks WHERE id=?", (task_id,)).fetchone()
            if not approval or not task or task["status"] != "awaiting_approval":
                return False
            if stale:
                db.execute("UPDATE approvals SET status='expired' WHERE id=?", (decision.approval_id,))
                self.store._event(db, task_id, "approval_stale", {"id": decision.approval_id, "reason": stale})
            else:
                db.execute("UPDATE approvals SET status=? WHERE id=?",
                           ("approved" if decision.approved else "rejected", decision.approval_id))
                self.store._event(db, task_id, "approval_decision",
                                  {"id": decision.approval_id, "approved": decision.approved})
            # Задача продолжит с сохранённого места; для устаревшего действия она создаст новый запрос.
            db.execute("UPDATE tasks SET status='queued',owner_pid=NULL,owner_start=NULL WHERE id=?", (task_id,))
            self.store._event(db, task_id, "state", {"status": "queued"})
        self.wake.set()
        if stale:
            raise ApprovalStale(stale)
        return True

    def cancel(self, task_id: str) -> None:
        with self.lock:
            if (not self.store.transition(task_id, "cancelled", expected={"queued", "interrupted", "awaiting_approval"})
                    and self.store.transition(task_id, "cancel_requested", expected={"running"})):
                self.cancel_events.setdefault(task_id, threading.Event()).set()
            with self.store.connection() as db:
                db.execute("UPDATE approvals SET status='cancelled' WHERE task_id=? AND status IN ('pending','approved','rejected')",
                           (task_id,))
        History(self.store).complete(task_id)

    def _confirm(self, task_id: str, name: str, arguments: dict) -> bool:
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except ValueError:
                arguments = {"raw": arguments}
        arguments = dict(arguments)
        if name in {"write_file", "edit_file"}:
            arguments["preview_diff"] = self._preview_diff(task_id, name, arguments)
        # Ревизия рабочей папки входит в отпечаток: после изменения файлов то же
        # действие считается новым и требует нового подтверждения.
        revision = self._revision(task_id)
        if revision is not None:
            arguments["workspace_revision"] = revision
        digest = fingerprint(name, arguments)
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status FROM tasks WHERE id=?", (task_id,)).fetchone()
            if self.stop_event.is_set() or not row or row["status"] != "running":
                return False
            existing = db.execute("SELECT * FROM approvals WHERE task_id=? AND digest=? "
                                  "AND status IN ('pending','approved','rejected') ORDER BY rowid DESC LIMIT 1",
                                  (task_id, digest)).fetchone()
            if existing and existing["status"] in {"approved", "rejected"}:
                db.execute("UPDATE approvals SET status='consumed' WHERE id=?", (existing["id"],))
                return existing["status"] == "approved"
            db.execute("UPDATE approvals SET status='superseded' WHERE task_id=? AND digest!=? "
                       "AND status IN ('pending','approved','rejected')", (task_id, digest))
            if not existing:
                identifier = uuid.uuid4().hex
                db.execute("INSERT INTO approvals VALUES(?,?,?,?,?,'pending',?)",
                           (identifier, task_id, name, json.dumps(arguments), digest, self.store.now()))
                self.store._event(db, task_id, "approval", {"id": identifier, "name": name})
            deferred = db.execute("SELECT id FROM actions WHERE task_id=? AND status='running' "
                                  "AND json_extract(payload,'$.stage')='tool' ORDER BY rowid DESC LIMIT 1",
                                  (task_id,)).fetchone()
            if deferred:
                db.execute("UPDATE actions SET status='finished',result=? WHERE id=?",
                           (json.dumps({"deferred": True}), deferred["id"]))
                self.store._event(db, task_id, "action", {"action_id": deferred["id"], "status": "finished"})
            db.execute("UPDATE tasks SET status='awaiting_approval',owner_pid=NULL,owner_start=NULL WHERE id=?", (task_id,))
            self.store._event(db, task_id, "state", {"status": "awaiting_approval"})
        raise ApprovalPending()

    def _revision(self, task_id: str) -> str | None:
        """Отпечаток текущего состояния рабочей папки задачи или None, если папки нет."""
        try:
            task = self.store.task(task_id)
            root = (self.projects.workspace_path(self.projects.show(task["project_id"]))
                    if task["project_id"] else self.data_dir / "projects" / task_id)
            if not root.is_dir():
                return None
            snapshots = self.data_dir / "runs" / task_id / "snapshots.git"
            if snapshots.is_dir():
                snaps = Snapshots(Workspace(root), snapshots)
                return hashlib.sha256((snaps.head() + snaps.diff_since()).encode()).hexdigest()
            return tree_revision(root)
        except (KeyError, OSError, ToolError, ProjectPathError, subprocess.SubprocessError):
            return None

    def _preview_diff(self, task_id: str, name: str, arguments: dict) -> str:
        try:
            project_id = self.store.task(task_id)["project_id"]
            root = (self.projects.workspace_path(self.projects.show(project_id))
                    if project_id else self.data_dir / "projects" / task_id)
            workspace = Workspace(root)
            target = workspace.resolve(arguments["path"])
            old = ""
            if target.is_file():
                with workspace.open_file(arguments["path"]) as stream:
                    old = stream.read(256_001)
                if len(old) > 256_000:
                    return "Файл слишком велик для предпросмотра"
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
        except (KeyError, OSError, ToolError, UnicodeError, ProjectPathError) as error:
            return f"Предпросмотр недоступен: {type(error).__name__}"

    def _loop(self) -> None:
        with suppress(sqlite3.Error):
            self.video.recover()
        with suppress(sqlite3.Error):
            self.media.restore_legacy_frames()
        while not self.stop_event.is_set():
            self.last_poll_at = self.store.now()
            scheduling = getattr(self.router.cfg, "scheduling", None)
            try:
                row = self.store.claim_next(
                    panel_only=True,
                    prefer_group=self.last_group if scheduling is None or scheduling.group_by_model else None,
                    max_wait_s=scheduling.max_wait_s if scheduling else 600)
            except sqlite3.OperationalError:
                self.claim_error = True
                self.stop_event.wait(0.5)
                continue
            self.claim_error = False
            if row is None:
                self.wake.wait(0.5)
                self.wake.clear()
                continue
            task_id = row["id"]
            self.active_task_id = task_id
            with self.lock:
                cancel = self.cancel_events.setdefault(task_id, threading.Event())
            try:
                self._run_job(row, cancel)
            finally:
                self.active_task_id = None
                self.last_group = gpu_group(row["kind"], row.get("job_role"))
                self._prewarm_next()

    def _prewarm_next(self) -> None:
        """Прогреть роль следующей задачи в фоне, если она другая и помещается в видеопамять."""
        scheduling = getattr(self.router.cfg, "scheduling", None)
        if self.planner is None or scheduling is None or not scheduling.prewarm:
            return
        with self.store.connection() as db:
            candidates = db.execute("""SELECT tasks.*, panel_jobs.role AS job_role FROM tasks
                JOIN panel_jobs ON panel_jobs.task_id=tasks.id WHERE tasks.status='queued'
                ORDER BY tasks.created,tasks.id LIMIT 50""").fetchall()
        row = pick_candidate(candidates, self.last_group, scheduling.max_wait_s, datetime.now(UTC))
        if row is None or row["kind"] not in {"code", "chat"}:
            return
        group = gpu_group(row["kind"], row["job_role"])
        if group == self.last_group:
            return
        role = row["job_role"]
        threading.Thread(target=lambda: self.store_prewarm(row["id"], role), daemon=True,
                         name="agentos-prewarm").start()

    def store_prewarm(self, task_id: str, role: str) -> None:
        with self.gpu.idle_image_lock() as idle:
            done, reason = (self.planner.prewarm(role) if idle else (False, "видеопамять занята"))
        with self.store.connection() as db:
            self.store._event(db, task_id, "prewarm", {"role": role, "done": done, "reason": reason})

    def _run_job(self, row, cancel):
        task_id = row["id"]
        # Внешний адаптер может бросить неизвестный класс исключения. После
        # фиксации исхода не выводим его текст из потока и обслуживаем очередь.
        with suppress(Exception):
            try:
                if not cancel.is_set() and not self.stop_event.is_set():
                    with self.store.connection() as db:
                        job = db.execute("SELECT * FROM panel_jobs WHERE task_id=?", (task_id,)).fetchone()
                    if job is None:
                        raise LookupError("Задание исчезло из очереди")
                    self._execute(row, job, cancel)
            except (LookupError, *HANDLED_ERRORS) as error:
                if not cancel.is_set() and not self.stop_event.is_set():
                    self.store.fail_active(task_id, type(error).__name__,
                                           status="error" if row["kind"] == "code" else "failed")
            finally:
                with self.lock:
                    try:
                        self._settle(task_id, cancel, sys.exception())
                    finally:
                        self.cancel_events.pop(task_id, None)
                        History(self.store).complete(task_id)
                        from ..core.memory import ProjectMemory
                        with suppress(ValueError, KeyError):
                            ProjectMemory(self.store).summarize(task_id)

    def _execute(self, row, job, cancel):
        task_id = row["id"]
        options = json.loads(job["options"])
        if row["kind"] == "chat":
            if not local_ollama(self.router):
                raise ValueError("Диалог использует только локальную Ollama")
            from ..core.memory import ProjectMemory
            history = History(self.store)
            messages = [{"role": "system", "content": "Ответь пользователю. Не раскрывай скрытые рассуждения."}]
            messages += ProjectMemory(self.store).context(row["project_id"], row["chat_id"], row["request"])
            messages += history.context(row["chat_id"], through_task=task_id)
            with self.gpu.model_work(on_wait=lambda reason: self.media.event(
                    task_id, "stage", {"stage": "gpu_wait", "reason": reason}), cancel=cancel):
                action = self.store.begin_action(task_id, {"stage": "model", "role": job["role"]})
                reply = TaskService(self.router, self.data_dir)._observed_chat(
                    task_id, job["role"], messages, num_predict=2048)
                self.store.finish_action(action, {"message": {"role": "assistant", "content": reply.content}})
            if cancel.is_set() or self.stop_event.is_set():
                return
            self.store.transition(task_id, "done", expected={"running"})
            history.complete(task_id, reply.content)
        elif row["kind"] == "code":
            if self.router.cfg.sandbox.mode != "docker" or self.router.cfg.sandbox.allow_network:
                raise ValueError("Панель требует Docker-песочницу без сети")
            if options.get("repository_snapshot"):
                outcome = coding_sprint.run(self, row, options, cancel)
                self.store.transition(task_id, outcome, expected={"running", "cancel_requested"}
                                      if outcome in {"cancelled", "interrupted"} else {"running"})
                return
            image = (image_for_stack(options["stack"], self.router.cfg.sandbox.image)
                     if options.get("stack") else None)
            TaskService(self.router, self.data_dir).run(
                resume=task_id, role=job["role"], verify=job["verify"],
                workspace=(None if row["project_id"] else self.data_dir / "projects" / task_id),
                confirm=lambda name, args: self._confirm(task_id, name, args),
                autonomy=options.get("autonomy", "autonomous-in-sandbox"),
                max_steps=options.get("max_steps", 24), timeout_s=options.get("timeout_s", 28800),
                sandbox_image=image, cancel_event=cancel, interrupt_event=self.stop_event,
                read_only_workspace=True, stack=options.get("stack") or stacks.DEFAULT,
                unity_version=options.get("unity_version"),
                use_memory=self._memory_enabled(row),
                context_messages=self._context(row))
        elif row["kind"] == "video":
            final = self.video.run(row, options, cancel)
            if self.store.transition(task_id, final, expected={"running"}) and final == "failed":
                self.video.series.retry_transient(row)
        elif row["kind"] == "research":
            final = self.research.run(row, options, cancel)
            self.store.transition(task_id, final, expected={"running"})
        else:
            try:
                final = self.media.run(row, options, cancel)
            except (LookupError, *HANDLED_ERRORS) as error:
                if row["kind"] == "image" and not (cancel.is_set() or self.stop_event.is_set()):
                    if isinstance(error, MediaSaveError):
                        code, message = "image_save", str(error)
                    elif isinstance(error, ImageModeError):
                        code, message = "image_mode", str(error)
                    elif isinstance(error, ArtReviewUnavailable):
                        code, message = "review_unavailable", str(error)
                    elif isinstance(error, ArtReviewDenied):
                        code, message = "content_review", str(error)
                    elif isinstance(error, LookupError) or (self.media.latest(task_id, "stage") or {}).get("stage") == "generate":
                        code, message = "image_provider", "Провайдер не завершил генерацию."
                    else:
                        code, message = "image_failed", "Не удалось подготовить или сохранить изображение."
                    self.media.event(task_id, "image_failure", {"code": code, "message": message})
                raise
            self.store.transition(task_id, final, expected={"running"})

    def _memory_enabled(self, row):
        from ..core.memory import ProjectMemory
        return ProjectMemory(self.store).enabled(row["project_id"], row["chat_id"])

    def _context(self, row):
        from ..core.memory import ProjectMemory
        history = History(self.store).context(row["chat_id"], row["id"]) if row["chat_id"] else []
        return ProjectMemory(self.store).context(row["project_id"], row["chat_id"], row["request"]) + history

    def _settle(self, task_id, cancel, unexpected):
        active = {"running", "awaiting_approval", "cancel_requested"}
        if cancel.is_set() and not self.stop_event.is_set():
            self.store.mark_unknown(task_id)
            self.store.transition(task_id, "cancelled", expected=active)
        elif self.stop_event.is_set():
            self.store.interrupt(task_id, expected=active | {"interrupted"})
        elif isinstance(unexpected, Exception):
            self.media.event(task_id, "error", {"type": type(unexpected).__name__})
            self.store.interrupt(task_id, expected=active)


def create_app(router, data_dir: str | Path, token: str | None = None,
               allowed_hosts: tuple[str, ...] = ("127.0.0.1", "localhost"),
               image_providers=None) -> FastAPI:
    """Создать API, доступный только с токеном владельца."""
    secret = token or os.environ.get("AGENTOS_PANEL_TOKEN", "")
    if not secret:
        raise ValueError("Задайте AGENTOS_PANEL_TOKEN в .env")
    worker = PanelWorker(router, Path(data_dir).expanduser().resolve(), image_providers)
    projects = ProjectRegistry(worker.store, worker.data_dir, router.cfg)
    administration = ProjectAdmin(projects)
    assets = {}
    page_path = Path(__file__).parent / "panel.html"

    @asynccontextmanager
    async def lifespan(_app):
        assets.clear()
        # Статика закреплена за процессом, который зарегистрировал маршруты API.
        assets[page_path] = _static_entry(page_path)
        for path in STATIC_DIR.rglob("*"):
            if STATIC_NAME.fullmatch(path.relative_to(STATIC_DIR).as_posix()) and path.is_file() and not path.is_symlink():
                assets[path] = _static_entry(path)
        worker.start()
        telegram_thread = None
        if router.cfg.telegram.enabled and router.cfg.telegram.polling and os.getenv("TELEGRAM_BOT_TOKEN"):
            from ..integrations.telegram_bot import TelegramBot

            telegram_thread = threading.Thread(target=TelegramBot(worker).poll_loop, daemon=True)
            telegram_thread.start()
        try:
            yield
        finally:
            worker.stop()
            if telegram_thread:
                await asyncio.to_thread(telegram_thread.join, 11)

    app = FastAPI(title="Agent-OS", lifespan=lifespan)
    app.state.worker = worker

    @app.exception_handler(ProjectPathMissing)
    async def project_path_missing(_request: Request, error: ProjectPathMissing):
        return JSONResponse({"code": error.code, "detail": error.detail}, status_code=404)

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

    from .activity import routes as activity_routes

    app.include_router(activity_routes(worker, authorize))
    app.include_router(media_routes(worker, authorize))
    app.include_router(video_routes(worker, authorize))
    app.include_router(research_routes(worker, authorize))
    app.include_router(history_routes(worker, authorize))
    app.include_router(system_routes(worker, authorize))

    @app.get("/", response_class=HTMLResponse)
    def page(request: Request) -> Response:
        return static_response(request, page_path, "text/html; charset=utf-8",
                               {"Content-Security-Policy": PAGE_POLICY, "Cache-Control": "no-cache",
                                "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}, assets.get(page_path))

    @app.get("/static/{name:path}", include_in_schema=False)
    def static_file(name: str, request: Request):
        """Отдать файл статики панели по белому списку имён, без выхода из каталога."""
        match = STATIC_NAME.fullmatch(name)
        target = STATIC_DIR / name
        if not match or (target not in assets if assets else target.is_symlink() or not target.is_file()):
            raise HTTPException(404, "Файл не найден")
        return static_response(request, target, STATIC_TYPES[match.group(1)],
                               {"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"}, assets.get(target))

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

    return app
