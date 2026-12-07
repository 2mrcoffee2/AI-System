"""Инкрементальный индекс файлов рабочей папки и инструмент find_code."""

from __future__ import annotations

from pydantic import BaseModel, Field

from ..core.memory import VectorIndex, chunk_markdown, chunk_python
from ..tools import Snapshots, Workspace
from ..tools.base import Tool, ToolRegistry


class RepoIndexer:
    def __init__(self, workspace: Workspace, index: VectorIndex):
        self.ws = workspace
        self.index = index

    def update_path(self, relative: str) -> None:
        path = self.ws.resolve(relative)
        if path.suffix not in {".py", ".md"}:
            return
        if not path.is_file():
            self.index.add(relative, [])
            return
        source = path.read_text(encoding="utf-8", errors="replace")
        chunks = chunk_python(source) if path.suffix == ".py" else chunk_markdown(source)
        self.index.add(relative, chunks)

    def update_from_snapshot(self, snapshots: Snapshots, ref: str = "HEAD") -> list[str]:
        paths = snapshots.changed_paths(ref)
        for path in paths:
            self.update_path(path)
        return paths

    def find_code(self, query: str, limit: int = 5) -> str:
        hits = self.index.search(query, limit)
        return "\n\n".join(
            f"{hit['path']}:{hit['start_line']}-{hit['end_line']}\n{hit['content']}"
            for hit in hits) or "Совпадений нет."


class FindCodeArgs(BaseModel):
    query: str = Field(min_length=1, description="Что найти в коде")
    limit: int = Field(default=5, ge=1, le=20)


def register_find_code(registry: ToolRegistry, indexer: RepoIndexer) -> None:
    registry.register(Tool("find_code", "Найти подходящий фрагмент кода по смыслу.",
                           FindCodeArgs, lambda args: indexer.find_code(args.query, args.limit)))
