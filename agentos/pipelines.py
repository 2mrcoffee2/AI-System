"""Единый диспетчер задач поверх существующих предметных конвейеров."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .routing import RouteDecision, classify_request


@dataclass(frozen=True)
class PipelineRequest:
    text: str
    workspace: Path
    contact_id: str | None = None
    template: str | None = None


@dataclass(frozen=True)
class PipelineResult:
    kind: str
    status: str
    artifact: str | None
    detail: str


class Pipeline(Protocol):
    """Спецификация → план → исполнение → проверка → выдача внутри адаптера."""

    def run(self, request: PipelineRequest) -> PipelineResult: ...


class CodePipeline:
    def __init__(self, router, data_dir: Path):
        self.router, self.data_dir = router, data_dir

    def run(self, request: PipelineRequest) -> PipelineResult:
        from .delivery import run_orchestrated
        result = run_orchestrated(request.text, self.router, self.data_dir,
                                  workspace=request.workspace, no_ask=True)
        return PipelineResult("code", result.status, str(result.archive) if result.archive else None,
                              str(result.report) if result.report else "Отчёт не создан")


class ScenePipeline:
    def __init__(self, router, data_dir: Path):
        self.router, self.data_dir = router, data_dir

    def run(self, request: PipelineRequest) -> PipelineResult:
        from .scene_pipeline import SceneRequirements, build_scene
        result = build_scene(SceneRequirements(description=request.text), self.router,
                             self.data_dir, request.workspace)
        return PipelineResult("3d", result.status, result.mesh, result.feedback)


class CommsPipeline:
    def __init__(self, router, data_dir: Path):
        self.router, self.data_dir = router, data_dir

    def run(self, request: PipelineRequest) -> PipelineResult:
        if not request.contact_id or not request.template:
            return PipelineResult("comms", "needs_input", None,
                                  "Укажите ID контакта и имя шаблона для черновика")
        from .communications import CommStore
        from .drafting import generate_draft
        store = CommStore(self.data_dir / "communications.sqlite")
        draft_id = generate_draft(store, self.router, request.contact_id,
                                  request.template, request.text)
        return PipelineResult("comms", "draft", draft_id,
                              "Черновик создан; отправка требует отдельного подтверждения")


class Dispatcher:
    def __init__(self, pipelines: dict[str, Pipeline]):
        self.pipelines = pipelines

    def run(self, decision: RouteDecision, request: PipelineRequest) -> PipelineResult:
        pipeline = self.pipelines.get(decision.kind)
        if pipeline is None:
            return PipelineResult("other", "needs_input", None,
                                  decision.reason or "Уточните тип задачи")
        return pipeline.run(request)


def dispatch_request(router, text: str, workspace: str | Path, data_dir: str | Path,
                     *, contact_id: str | None = None, template: str | None = None,
                     ask=None, extra_pipelines: dict[str, Pipeline] | None = None) -> PipelineResult:
    """Классифицировать один запрос и направить в существующий адаптер."""
    decision = classify_request(router, text, ask=ask)
    data = Path(data_dir).resolve()
    pipelines: dict[str, Pipeline] = {
        "code": CodePipeline(router, data),
        "3d": ScenePipeline(router, data),
        "comms": CommsPipeline(router, data),
        **(extra_pipelines or {}),
    }
    return Dispatcher(pipelines).run(decision, PipelineRequest(
        text=text, workspace=Path(workspace).resolve(), contact_id=contact_id,
        template=template))
