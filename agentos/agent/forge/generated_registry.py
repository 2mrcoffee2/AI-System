"""Поиск по сгенерированным инструментам и выдача ограниченного набора схем."""

from __future__ import annotations

from pathlib import Path

from ...core.memory import VectorIndex
from ...tools.base import ToolError
from .forge import ToolManifest, load_generated_tool, verification_problem


class GeneratedRegistry:
    def __init__(self, directory: str | Path, index_path: str | Path, router, *, use_memory: bool = True):
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.index = VectorIndex(index_path, router) if use_memory else None
        self.manifests: dict[str, ToolManifest] = {}
        # T19.12: инструменты, которые не включены, и причина (не проверен, изменён, не прошёл анализ).
        self.unverified: dict[str, str] = {}

    def _disable(self, name: str) -> None:
        self.manifests.pop(name, None)
        if self.index is not None:
            self.index.add(f"generated/{name}.md", [])

    def register(self, directory: str | Path) -> ToolManifest:
        """Включить инструмент, только если код совпадает с проверенным и проходит статический анализ."""
        from .tool_forge import scan_generated_source

        manifest = load_generated_tool(directory)
        if Path(directory).resolve().parent != self.directory:
            raise ValueError("Инструмент должен находиться в каталоге реестра")
        self.unverified.pop(manifest.name, None)
        if manifest.status == "revoked":
            self._disable(manifest.name)
            return manifest
        problem = verification_problem(directory, manifest)
        if problem is None:
            try:
                scan_generated_source((Path(directory) / "main.py").read_text(encoding="utf-8"))
            except ToolError as error:
                problem = "не прошёл статический анализ: " + str(error)
        if problem:
            self.unverified[manifest.name] = problem
            self._disable(manifest.name)
            return manifest
        self.manifests[manifest.name] = manifest
        if self.index is not None:
            self.index.add(f"generated/{manifest.name}.md", [(1, 1, manifest.description)])
        return manifest

    def load_all(self) -> None:
        for directory in sorted(self.directory.iterdir()):
            if directory.is_dir():
                try:
                    self.register(directory)
                except ValueError as error:
                    # Битый манифест одного инструмента не мешает остальным и уже завершённым задачам.
                    self.unverified[directory.name] = "манифест не прочитан: " + str(error)[:200]

    def search(self, query: str, top_k: int = 8) -> list[ToolManifest]:
        limit = min(max(top_k, 1), 8)
        if self.index is None:
            words = query.casefold().split()
            ranked = sorted(self.manifests.values(),
                            key=lambda item: sum(word in item.description.casefold() or
                                                 word in item.name.casefold() for word in words), reverse=True)
            return [item for item in ranked if any(word in (item.description + item.name).casefold()
                                                    for word in words)][:limit]
        hits = self.index.search(query, limit=limit)
        names = [Path(hit["path"]).stem for hit in hits]
        return [self.manifests[name] for name in names if name in self.manifests]

    @staticmethod
    def ollama_specs(manifests: list[ToolManifest]) -> list[dict]:
        return [{"type": "function", "function": {
            "name": manifest.name,
            "description": manifest.description,
            "parameters": manifest.input_schema,
        }} for manifest in manifests[:8]]
