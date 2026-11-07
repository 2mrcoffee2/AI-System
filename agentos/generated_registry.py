"""Поиск по сгенерированным инструментам и выдача ограниченного набора схем."""

from __future__ import annotations

from pathlib import Path

from .forge import ToolManifest, load_generated_tool
from .memory import VectorIndex


class GeneratedRegistry:
    def __init__(self, directory: str | Path, index_path: str | Path, router, *, use_memory: bool = True):
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.index = VectorIndex(index_path, router) if use_memory else None
        self.manifests: dict[str, ToolManifest] = {}

    def register(self, directory: str | Path) -> ToolManifest:
        manifest = load_generated_tool(directory)
        if Path(directory).resolve().parent != self.directory:
            raise ValueError("Инструмент должен находиться в каталоге реестра")
        if manifest.status == "revoked":
            self.manifests.pop(manifest.name, None)
            if self.index is not None:
                self.index.add(f"generated/{manifest.name}.md", [])
        else:
            self.manifests[manifest.name] = manifest
            if self.index is not None:
                self.index.add(f"generated/{manifest.name}.md", [(1, 1, manifest.description)])
        return manifest

    def load_all(self) -> None:
        for directory in sorted(self.directory.iterdir()):
            if directory.is_dir():
                self.register(directory)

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
