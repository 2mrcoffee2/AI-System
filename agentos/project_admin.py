"""Управление реестром и внутренними данными проекта из панели."""

import re
import shutil
from contextlib import contextmanager
from pathlib import Path
from threading import RLock

from .art_consent import ArtConsent
from .paths import (
    ProjectPathMissing,
    project_directory_available,
    reject_redirects,
    to_wsl_path,
)
from .project_sync import ProjectSync
from .stacks import require

ACTIVE = ("queued", "running", "awaiting_approval", "pause_requested", "cancel_requested")
PANEL_PROJECT_LOCK = RLock()


class ProjectConflict(ValueError):
    pass


class ProjectAdmin:
    def __init__(self, registry):
        self.registry = registry
        self.store = registry.store
        self.base = registry.data_dir

    @contextmanager
    def transaction(self):
        with PANEL_PROJECT_LOCK, self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def record(self, db, identifier, action, details="{}"):
        db.execute("INSERT INTO project_audit(project_id,timestamp,action,details) VALUES(?,?,?,?)",
                   (identifier, self.store.now(), action, details))

    @staticmethod
    def require_idle(db, identifier):
        marks = ",".join("?" for _ in ACTIVE)
        if db.execute(f"SELECT 1 FROM tasks WHERE project_id=? AND status IN ({marks})",
                      (identifier, *ACTIVE)).fetchone():
            raise ProjectConflict("Дождитесь завершения активных задач проекта")

    def local_folder(self, area, identifier):
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", identifier):
            raise ValueError("Некорректный идентификатор внутренних данных")
        candidate = self.base / area / identifier
        reject_redirects(candidate)
        return candidate

    def sync(self, project):
        cfg = self.registry.cfg
        source = to_wsl_path(project["windows_path"], repo_root=cfg.root, data_dir=self.base)
        if not any(root in source.parents for root in self.registry.allowed_roots()):
            raise PermissionError("Папка вне разрешённых корней")
        if not project_directory_available(source):
            raise ProjectPathMissing()
        local = self.local_folder("projects", project["id"])
        return ProjectSync(source, local / "work", local, cfg.projects.max_sync_file_mb)

    def require_clean(self, project):
        if project["mode_sync"] == "mirror" and self.sync(project).plan()["changes"]:
            raise ProjectConflict("У проекта есть изменения, ожидающие переноса в Windows")

    def details(self, identifier):
        project = self.registry.show(identifier)
        with self.store.connection() as db:
            meta = db.execute("SELECT description,stack,preset FROM project_metadata WHERE project_id=?",
                              (identifier,)).fetchone()
        return {**project, "detached": project["windows_path"].startswith("detached:"),
                **(dict(meta) if meta else {"description": "", "stack": "python", "preset": ""})}

    def overview(self, identifier):
        project = self.details(identifier)
        with self.store.connection() as db:
            counts = dict(db.execute("SELECT count(*) AS tasks, "
                                     "count(CASE WHEN kind='image' AND status='done' THEN 1 END) AS images "
                                     "FROM tasks WHERE project_id=? AND archived=0", (identifier,)).fetchone())
            recent = [dict(row) for row in db.execute("""SELECT t.id,t.project_id,t.request,t.kind,t.chat_id,t.status,
                COALESCE((SELECT timestamp FROM events WHERE task_id=t.id ORDER BY sequence DESC LIMIT 1),t.created) AS updated
                FROM tasks t WHERE t.project_id=? AND t.archived=0 ORDER BY updated DESC,t.id LIMIT 6""", (identifier,))]
        sync, code = "отвязана", None
        if not project["detached"]:
            try:
                if project["mode_sync"] == "mirror":
                    sync = "ожидает переноса" if self.sync(project).plan()["changes"] else "копия синхронизирована"
                else:
                    if not project_directory_available(Path(project["wsl_path"])):
                        raise ProjectPathMissing()
                    sync = "прямой доступ"
            except (ProjectPathMissing, FileNotFoundError, NotADirectoryError):
                sync, code = ProjectPathMissing.detail, ProjectPathMissing.code
            except (ValueError, RuntimeError, OSError):
                sync = "копия недоступна"
        return {**project, "counts": counts, "recent": recent, "activity_at": recent[0]["updated"] if recent else None,
                "sync_status": sync, "sync_code": code}

    def update(self, identifier, value):
        name = value.name.strip()
        if not re.fullmatch(r"[^/\\\x00-\x1f]{1,100}", name):
            raise ValueError("Имя проекта должно быть коротким и не содержать разделителей")
        require(value.stack)
        if value.preset and value.preset not in {item.name for item in self.registry.cfg.comfyui.presets}:
            raise ValueError("Пресет не найден")
        with self.transaction() as db:
            project = self.registry.show(identifier)
            if project["archived"]:
                raise ProjectConflict("Сначала восстановите проект")
            if project["privacy"] != value.privacy and value.privacy == "open" and not value.confirm_open:
                raise PermissionError("Открытый режим требует подтверждения")
            work = project["wsl_path"]
            if project["mode_sync"] != value.mode_sync:
                if not value.confirm_sync:
                    raise PermissionError("Смена синхронизации требует подтверждения")
                self.require_idle(db, identifier)
                sync = self.sync(project)
                self.require_clean(project)
                if value.mode_sync == "mirror":
                    sync.sync_in()
                    work = str(sync.work)
                else:
                    work = str(sync.source)
            if project["privacy"] != value.privacy:
                self.require_idle(db, identifier)
                db.execute("DELETE FROM settings WHERE key=?", (ArtConsent.key(identifier),))
                self.record(db, identifier, "privacy_changed", f"{project['privacy']} -> {value.privacy}")
            db.execute("UPDATE projects SET name=?,wsl_path=?,mode_sync=?,privacy=? WHERE id=?",
                       (name, work, value.mode_sync, value.privacy, identifier))
            db.execute("INSERT INTO project_metadata VALUES(?,?,?,?) ON CONFLICT(project_id) DO UPDATE SET "
                       "description=excluded.description,stack=excluded.stack,preset=excluded.preset",
                       (identifier, value.description, value.stack, value.preset))
            self.record(db, identifier, "project_updated")
        return self.details(identifier)

    def archive(self, identifier, archived):
        with self.transaction() as db:
            project = self.registry.show(identifier)
            if not archived and project["windows_path"].startswith("detached:"):
                raise ProjectConflict("Папка отвязана. Для нового подключения создайте проект")
            self.require_idle(db, identifier)
            db.execute("UPDATE projects SET archived=? WHERE id=?", (archived, identifier))
            if archived:
                db.execute("DELETE FROM settings WHERE key='current_project' AND value=?", (identifier,))
            self.record(db, identifier, "project_archived" if archived else "project_restored")
        return self.details(identifier)

    def delete(self, identifier, name, detach):
        with self.transaction() as db:
            project = db.execute("SELECT * FROM projects WHERE id=?", (identifier,)).fetchone()
            if not project:
                if db.execute("SELECT 1 FROM project_audit WHERE project_id=? AND action IN "
                              "('project_deleted','project_detached')", (identifier,)).fetchone():
                    return
                raise KeyError(identifier)
            if project["name"] != name:
                raise PermissionError("Введите точное имя проекта")
            self.require_idle(db, identifier)
            already_detached = project["windows_path"].startswith("detached:")
            if not already_detached:
                self.require_clean(dict(project))
            if detach:
                if already_detached:
                    return
                db.execute("UPDATE projects SET archived=1,windows_path=? WHERE id=?",
                           ("detached:" + identifier, identifier))
                db.execute("DELETE FROM settings WHERE key='current_project' AND value=?", (identifier,))
                self.record(db, identifier, "project_detached")
                return
            owned = "SELECT id FROM tasks WHERE project_id=?"
            folders = [self.local_folder("projects", identifier), self.local_folder("runs", identifier)]
            for row in db.execute(owned, (identifier,)):
                folders.extend(self.local_folder(area, row["id"]) for area in ("projects", "runs"))
            for folder in folders:
                if folder.exists():
                    shutil.rmtree(folder)
            chats = "SELECT id FROM chats WHERE project_id=?"
            db.execute(f"DELETE FROM messages WHERE chat_id IN ({chats}) OR task_id IN ({owned})", (identifier, identifier))
            db.execute(f"DELETE FROM telegram_bindings WHERE chat_id IN ({chats})", (identifier,))
            for table in ("continuations", "approvals", "checkpoints", "steps", "summaries", "events", "actions",
                          "panel_jobs", "telegram_updates"):
                db.execute(f"DELETE FROM {table} WHERE task_id IN ({owned})", (identifier,))
            db.execute("DELETE FROM tasks WHERE project_id=?", (identifier,))
            for table in ("chats", "project_memory", "project_preferences"):
                db.execute(f"DELETE FROM {table} WHERE project_id=?", (identifier,))
            db.execute("DELETE FROM settings WHERE (key='current_project' AND value=?) OR key=?",
                       (identifier, ArtConsent.key(identifier)))
            db.execute("DELETE FROM projects WHERE id=?", (identifier,))
            self.record(db, identifier, "project_deleted")
