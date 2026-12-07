from agentos.agent.code_index import RepoIndexer, register_find_code
from agentos.core.memory import VectorIndex
from agentos.tools import Snapshots, ToolRegistry, Workspace


def test_index_updates_from_snapshot_diff(tmp_path):
    class Fake:
        def __init__(self):
            self.texts = []

        def embed(self, texts):
            self.texts.extend(texts)
            return [[1.0, 0.0] for _ in texts]

    ws = Workspace(tmp_path / "work")
    snaps = Snapshots(ws)
    model = Fake()
    indexer = RepoIndexer(ws, VectorIndex(tmp_path / "index.sqlite", model))
    (ws.root / "a.py").write_text("def add():\n    return 1\n")
    ref = snaps.head()
    assert indexer.update_from_snapshot(snaps, ref) == ["a.py"]
    snaps.snapshot("первый")
    (ws.root / "a.py").write_text("def add():\n    return 1\n\ndef sub():\n    return 2\n")
    indexer.update_from_snapshot(snaps)
    assert model.texts.count("def add():\n    return 1") == 1
    registry = ToolRegistry()
    register_find_code(registry, indexer)
    assert "a.py:" in registry.call("find_code", {"query": "код"}).output
