from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from agentos.delivery import archive_workspace, run_orchestrated
from agentos.tools import ToolError, Workspace


def test_archive_excludes_secrets_and_git(tmp_path):
    ws = Workspace(tmp_path / "work")
    (ws.root / "app.py").write_text("VALUE = 1")
    (ws.root / ".env").write_text("SECRET=hidden")
    (ws.root / ".git").mkdir()
    (ws.root / ".git" / "config").write_text("unsafe")
    archive = archive_workspace(ws, tmp_path / "result.zip")
    with ZipFile(archive) as opened:
        assert opened.namelist() == ["app.py"]


def test_orchestrator_rejects_local_execution(tmp_path):
    router = SimpleNamespace(cfg=SimpleNamespace(sandbox=SimpleNamespace(mode="local")))
    with pytest.raises(ToolError, match="Docker"):
        run_orchestrated("задача", router, tmp_path)
