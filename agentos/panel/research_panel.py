"""Панельный сервис вкладки «Исследования»: разрешения, запуск, статус и экспорт.

Исследование — панельная задача `kind="research"` в существующей очереди `PanelWorker`.
Сеть идёт через `WebClient` (SSRF, лимиты, аудит, подтверждение), построенный под лимиты
пресета глубины. В тестах провайдеры и роутер заменяются fake-реализациями.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..agent.web_tools import WebClient
from ..core.config import ResearchDepth
from ..projects.project import Project
from ..studios.research.research_core import (
    ResearchBlocked,
    ResearchParams,
    ResearchStore,
    WebPageFetcher,
    WebSearchProvider,
)
from ..studios.research.research_pipeline import ResearchPipeline


class ResearchStart(BaseModel):
    project_id: str | None = None
    request: str = Field(min_length=1, max_length=20_000)
    depth: str = "standard"
    params: ResearchParams = Field(default_factory=ResearchParams)


class PanelResearch:
    """Запуск и чтение исследований; подключается к существующему PanelWorker."""

    def __init__(self, worker):
        self.worker = worker
        self.cfg = worker.router.cfg.research
        self.store = ResearchStore(worker.store)

    # ---------- разрешения ----------

    def project(self, project_id: str | None) -> dict | None:
        if project_id is None:
            return None
        try:
            return self.worker.projects.show(project_id)
        except KeyError:
            raise HTTPException(404, "Проект не найден") from None

    def require_scope(self, task, project_id):
        if task["kind"] != "research" or (project_id and task["project_id"] != project_id):
            raise HTTPException(404, "Исследование не найдено")
        if task["project_id"]:
            self.project(task["project_id"])

    def scoped_task(self, task_id: str) -> dict:
        try:
            return self.worker.store.task(task_id)
        except KeyError:
            raise HTTPException(404, "Исследование не найдено") from None

    def depth(self, name: str) -> ResearchDepth:
        preset = self.cfg.depths.get(name)
        if preset is None:
            raise HTTPException(422, f"Неизвестная глубина '{name}'. Доступно: {', '.join(sorted(self.cfg.depths))}")
        return preset

    def role(self, params: ResearchParams) -> str:
        role = params.role or self.cfg.analyze_role
        if role not in self.worker.router.cfg.roles:
            raise HTTPException(422, f"Роль '{role}' отсутствует в конфигурации Ollama")
        return role

    def permissions(self, project_id: str | None) -> dict:
        project = self.project(project_id) if project_id else None
        return {
            "search_enabled": bool(self.cfg.search_enabled),
            "fetch_enabled": bool(self.cfg.fetch_enabled),
            "project_mode": (project or {}).get("privacy", "confidential"),
            "cloud_enabled": bool(self.worker.router.cfg.cloud.enabled),
        }

    def blockers(self, project_id: str | None, params: ResearchParams) -> list[str]:
        """Причины, по которым исследование не может стартовать (понятный текст)."""
        reasons: list[str] = []
        permissions = self.permissions(project_id)
        if not permissions["search_enabled"]:
            reasons.append("Не настроено: интернет-поиск выключен (research.search_enabled)")
        if params.read_pages and not permissions["fetch_enabled"]:
            reasons.append("Не настроено: получение страниц выключено (research.fetch_enabled)")
        if permissions["project_mode"] != "open":
            reasons.append("Проект в режиме confidential: интернет-доступ требует режима open")
        return reasons

    # ---------- запуск ----------

    def enqueue(self, project_id: str | None, request: str, depth_name: str, params: ResearchParams) -> str:
        depth = self.depth(depth_name)
        role = self.role(params)
        if params.role and params.role not in self.worker.router.cfg.roles:
            raise HTTPException(422, f"Роль '{params.role}' отсутствует в конфигурации Ollama")
        blockers = self.blockers(project_id, params)
        if blockers:
            raise HTTPException(403, " · ".join(blockers))
        options = {
            "request": request,
            "depth": depth_name,
            "depth_cfg": depth.model_dump(),
            "params": params.model_dump(),
            "role": role,
            "permissions": self.permissions(project_id),
        }
        research_id = self.worker.enqueue_many(project_id, "research", [(request, "", options, None)])[0]
        self.store.create(research_id, project_id, request, depth_name, params.model_dump(),
                          role, self.permissions(project_id))
        return research_id

    # ---------- исполнение (вызывается PanelWorker._execute) ----------

    def run(self, task, options, cancel):
        task_id = task["id"]
        depth = ResearchDepth.model_validate(options["depth_cfg"])
        params = ResearchParams.model_validate(options["params"])
        role = options["role"]
        decompose_role = self.cfg.decompose_role or "small"
        project = self.project(task["project_id"]) if task["project_id"] else None
        project_obj = Project(project["name"], Path(project["wsl_path"]), project["privacy"]) if project else None
        client = WebClient(self.worker.router.cfg, project_obj,
                           max_bytes=depth.page_max_chars, timeout_s=depth.page_timeout_s)
        pipeline = ResearchPipeline(
            research_id=task_id, request=options["request"], depth=depth, params=params,
            search_provider=WebSearchProvider(client), page_fetcher=WebPageFetcher(client),
            router=self.worker.router, store=self.store, cancel=cancel,
            role=role, decompose_role=decompose_role,
        )
        self._emit(task_id, "research_stage", {"stage": "started", "depth": options["depth"]})
        pipeline.run()
        self.store.set_status(task_id, "completed")
        self._emit(task_id, "research_stage", {"stage": "completed"})
        return "completed"

    def _emit(self, task_id, component, payload):
        self.worker.media.event(task_id, component, payload)

    # ---------- чтение ----------

    def status(self, task_id: str) -> dict:
        try:
            research = self.store.get(task_id)
        except KeyError:
            raise HTTPException(404, "Исследование не найдено") from None
        return {
            **research,
            "steps": self.store.steps(task_id),
            "sources": self.store.sources(task_id),
            "rows": self.store.rows(task_id),
            "report": self.store.report(task_id),
            "blockers": self.blockers(research.get("project_id"), ResearchParams.model_validate(research["params"])),
        }

    def list(self, project_id: str | None) -> list[dict]:
        return [self.status(item["id"]) for item in self.store.list(project_id)]

    def repeat(self, task_id: str) -> str:
        research = self.store.get(task_id)
        return self.enqueue(research["project_id"], research["request"], research["depth"],
                            ResearchParams.model_validate(research["params"]))

    def delete(self, task_id: str) -> None:
        try:
            self.store.get(task_id)
        except KeyError:
            raise HTTPException(404, "Исследование не найдено") from None
        self.store.delete(task_id)

    # ---------- экспорт ----------

    def export_csv(self, task_id: str) -> tuple[str, str]:
        rows = self.store.rows(task_id)
        if not rows:
            raise HTTPException(404, "Таблица не собиралась для этого исследования")
        columns = (rows[0]["fields"].get("columns") or []) if rows else []
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow([*columns, "sources"])
        for row in rows:
            writer.writerow([*row["fields"].get("cells", []), ";".join(map(str, row["source_ids"]))])
        return buffer.getvalue(), "text/csv; charset=utf-8"

    def export_md(self, task_id: str) -> tuple[str, str]:
        report = self.store.report(task_id)
        if not report["markdown"]:
            raise HTTPException(404, "Отчёт ещё не готов")
        return report["markdown"], "text/markdown; charset=utf-8"


def research_routes(worker, authorize):
    routes = APIRouter(prefix="/research", dependencies=[Depends(authorize)])
    research = PanelResearch(worker)

    @routes.get("/permissions")
    def permissions(project_id: str | None = None):
        return research.permissions(project_id)

    @routes.get("/depths")
    def depths():
        return {"depths": {name: depth.model_dump() for name, depth in research.cfg.depths.items()},
                "roles": sorted(worker.router.cfg.roles)}

    @routes.post("/tasks", status_code=201)
    def enqueue(value: ResearchStart):
        try:
            return {"id": research.enqueue(value.project_id, value.request, value.depth, value.params)}
        except ResearchBlocked as error:
            raise HTTPException(403, str(error)) from error

    @routes.get("/tasks")
    def list_research(project_id: str | None = None):
        return {"items": research.list(project_id)}

    @routes.get("/tasks/{task_id}")
    def status(task_id: str):
        research.require_scope(research.scoped_task(task_id), None)
        return research.status(task_id)

    @routes.post("/tasks/{task_id}/cancel")
    def cancel(task_id: str, project_id: str | None = None):
        research.require_scope(research.scoped_task(task_id), project_id)
        worker.cancel(task_id)
        return {"ok": True}

    @routes.post("/tasks/{task_id}/repeat", status_code=201)
    def repeat(task_id: str):
        research.require_scope(research.scoped_task(task_id), None)
        return {"id": research.repeat(task_id)}

    @routes.delete("/tasks/{task_id}")
    def delete(task_id: str, project_id: str | None = None):
        research.require_scope(research.scoped_task(task_id), project_id)
        research.delete(task_id)
        return {"ok": True}

    @routes.get("/tasks/{task_id}/export.csv")
    def export_csv(task_id: str):
        research.require_scope(research.scoped_task(task_id), None)
        return research.export_csv(task_id)

    @routes.get("/tasks/{task_id}/export.md")
    def export_md(task_id: str):
        research.require_scope(research.scoped_task(task_id), None)
        return research.export_md(task_id)

    return routes
