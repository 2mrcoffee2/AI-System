"""Авторизованные маршруты диалогов, памяти и архива задач."""

import os
from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from ..core.conversations import History
from ..core.memory import ProjectMemory
from .media_common import local_ollama


class ChatInput(BaseModel):
    title: str = Field(default="Новый чат", min_length=1, max_length=120)
    project_id: str | None = None
    kind: str = Field(default="code", pattern="^(code|scene|image)$")
    memory_enabled: bool = False


class ChatEdit(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    archived: bool = False
    memory_enabled: bool = False


class MessageInput(BaseModel):
    content: str = Field(min_length=1, max_length=20000)
    role: str = Field(default="fast", pattern="^(fast|coder|heavy)$")


class NoteInput(BaseModel):
    content: str = Field(min_length=1, max_length=2000)


class MemoryToggle(BaseModel):
    enabled: bool


@contextmanager
def api_errors():
    try:
        yield
    except KeyError as error:
        raise HTTPException(404, "Запись не найдена в этом контексте") from error
    except (ValueError, RuntimeError) as error:
        raise HTTPException(409, str(error)) from error


def history_routes(worker, authorize):
    routes = APIRouter(dependencies=[Depends(authorize)])
    history, memory, store = History(worker.store), ProjectMemory(worker.store), worker.store

    @routes.get("/chats")
    def chats(project_id: str | None = None, unassigned: bool = False, kind: str = "code",
              q: str = Query("", max_length=120), archived: bool = False,
              order: str = Query("recent", pattern="^(recent|oldest|title)$"),
              offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100)):
        clause = "project_id IS NULL" if unassigned or not project_id else "project_id=?"
        args = [] if unassigned or not project_id else [project_id]
        sorting = {"recent": "updated DESC,id", "oldest": "updated,id", "title": "title,id"}[order]
        with store.connection() as db:
            return [dict(row) for row in db.execute(
                f"SELECT *, (SELECT status FROM tasks WHERE tasks.chat_id=chats.id "
                f"ORDER BY tasks.rowid DESC LIMIT 1) AS status FROM chats WHERE {clause} AND kind=? AND archived=? AND title LIKE ? "
                f"ORDER BY {sorting} LIMIT ? OFFSET ?", (*args, kind, archived, "%" + q + "%", limit, offset))]

    @routes.post("/chats", status_code=201)
    def new_chat(value: ChatInput):
        with api_errors():
            return history.create(**value.model_dump())

    @routes.get("/chats/{chat_id}")
    def chat(chat_id: str, after: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=100)):
        with api_errors():
            result = history.chat(chat_id)
            with store.connection() as db:
                result["messages"] = [dict(row) for row in db.execute(
                    "SELECT * FROM messages WHERE chat_id=? AND sequence>? ORDER BY sequence LIMIT ?",
                    (chat_id, after, limit))]
                result["tasks"] = [dict(row) for row in db.execute(
                    "SELECT id,status,kind,created FROM tasks WHERE chat_id=? AND archived=0 "
                    "ORDER BY created DESC,rowid DESC LIMIT 100", (chat_id,))]
            return result

    @routes.patch("/chats/{chat_id}")
    def edit_chat(chat_id: str, value: ChatEdit):
        with api_errors():
            history.chat(chat_id)
            with store.connection() as db:
                if value.archived and db.execute("SELECT 1 FROM tasks WHERE chat_id=? AND "
                        "status IN ('queued','running','awaiting_approval','cancel_requested')", (chat_id,)).fetchone():
                    raise RuntimeError("Сначала отмените или завершите активные задачи диалога")
                db.execute("UPDATE chats SET title=?,archived=?,memory_enabled=? WHERE id=?",
                           (value.title.strip(), value.archived, value.memory_enabled, chat_id))
            return history.chat(chat_id)

    @routes.post("/chats/{chat_id}/messages", status_code=201)
    def message(chat_id: str, value: MessageInput):
        with api_errors():
            chat = history.chat(chat_id)
            if not local_ollama(worker.router) or value.role not in worker.router.cfg.roles:
                raise ValueError("Нужна настроенная роль локальной Ollama")
            if chat["kind"] != "code":
                raise ValueError("Для 3D/изображений используйте форму задания соответствующего раздела")
            if chat["archived"]:
                raise ValueError("Сначала восстановите диалог из архива")
            if not worker.health()["alive"] or worker.stop_event.is_set():
                raise HTTPException(503, "Worker остановлен. Перезапустите backend панели")
            identifier = worker.enqueue(value.content, "", chat["project_id"], "chat",
                                        {"chat_id": chat_id, "role": value.role})
            return {"id": identifier}

    @routes.get("/preferences")
    def preferences():
        cfg = worker.router.cfg
        return {"roles": {name: {"model": role.model, "timeout_s": role.timeout_s,
                                 "think": role.think} for name, role in cfg.roles.items()},
                "comfyui": {"enabled": cfg.comfyui.enabled, "endpoint": cfg.comfyui.endpoint},
                "cloud_enabled": cfg.cloud.enabled, "sandbox": cfg.sandbox.mode,
                "secrets_configured": {name: bool(os.environ.get(name)) for name in (
                    "TELEGRAM_BOT_TOKEN", "AGENTOS_PANEL_TOKEN", "GROQ_API_KEY", "OPENROUTER_API_KEY")},
                "approval_expiry": None, "configuration": "config.local.yaml / .env, затем перезапуск панели"}

    @routes.get("/projects/{project_id}/memory")
    def notes(project_id: str, q: str = Query("", max_length=500)):
        with api_errors():
            worker.projects.show(project_id)
            return {"enabled": memory.enabled(project_id), "notes": memory.notes(project_id, q)}

    @routes.put("/projects/{project_id}/memory")
    def toggle(project_id: str, value: MemoryToggle):
        with api_errors():
            memory.toggle(project_id, value.enabled)
            return {"enabled": value.enabled}

    @routes.post("/projects/{project_id}/memory", status_code=201)
    def add_note(project_id: str, value: NoteInput):
        with api_errors():
            return {"id": memory.save(project_id, value.content)}

    @routes.put("/projects/{project_id}/memory/{note_id}")
    def edit_note(project_id: str, note_id: str, value: NoteInput):
        with api_errors():
            return {"id": memory.save(project_id, value.content, identifier=note_id)}

    @routes.delete("/projects/{project_id}/memory/{note_id}")
    def delete_note(project_id: str, note_id: str):
        with api_errors():
            memory.delete(project_id, note_id)
            return {"ok": True}

    @routes.delete("/tasks/{task_id}/queue")
    def remove_queued(task_id: str):
        with api_errors():
            if not store.transition(task_id, "cancelled", expected={"queued"}):
                raise RuntimeError("Задача уже начала выполняться. Используйте запрос отмены")
            history.complete(task_id)
            return {"status": "cancelled", "artifacts_retained": True}

    @routes.delete("/tasks/{task_id}/history")
    def archive_task(task_id: str):
        with api_errors(), store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            task = store.task(task_id)
            if task["status"] in {"queued", "running", "awaiting_approval", "cancel_requested", "pause_requested"}:
                raise RuntimeError("Активную задачу нельзя скрыть. Сначала отмените или завершите её")
            db.execute("UPDATE tasks SET archived=1 WHERE id=?", (task_id,))
            store._event(db, task_id, "history_archived", {"artifacts_retained": True})
            return {"archived": True, "artifacts_retained": True, "history_retained": True}

    return routes
