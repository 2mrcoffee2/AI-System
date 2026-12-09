"""Очередь задач панели: воркер, диспетчер по kind, отмена и восстановление.

Выделено из panel.py (P5). Здесь нет ни одного маршрута: HTTP-слой — в
`routes_tasks.py` и `app.py`, схемы запросов — в `schemas.py`.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import threading
import uuid
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path

from ..agent import coding_sprint
from ..agent.engine import HANDLED_ERRORS, ApprovalPending, TaskService
from ..core import stacks
from ..core.conversations import History, fingerprint
from ..core.gpu import GpuCoordinator
from ..core.paths import (
    ProjectPathError,
)
from ..core.state import Store, gpu_group, pick_candidate
from ..core.task_view import GPU_WAIT_SQL
from ..projects.project import ProjectRegistry
from ..studios.image.art_review import ArtReviewDenied, ArtReviewUnavailable
from ..studios.image.comfyui import ImageModeError
from ..studios.scene.model_versions import reserve as reserve_scene_version
from ..tools import Snapshots, Workspace
from ..tools.base import ToolError
from ..tools.sandbox import image_for_stack
from .media_common import MediaSaveError, local_ollama
from .model_planner import ModelPlanner
from .panel_media import PanelMedia
from .panel_video import PanelVideo
from .project_admin import PANEL_PROJECT_LOCK
from .research_panel import PanelResearch
from .schemas import ApprovalDecision, NewTask

APPROVAL_MAX_AGE_S = 24 * 3600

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
