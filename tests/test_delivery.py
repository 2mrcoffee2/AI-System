from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from agentos.agent.delivery import archive_workspace, run_orchestrated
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


def test_archive_cannot_include_its_own_output(tmp_path):
    ws = Workspace(tmp_path / "work")
    with pytest.raises(ToolError, match="вне рабочей"):
        archive_workspace(ws, ws.root / "result.zip")
    assert not (ws.root / "result.zip").exists()


@pytest.mark.security
def test_archive_rechecks_file_at_open_after_symlink_swap(tmp_path, monkeypatch):
    ws = Workspace(tmp_path / "work")
    target = ws.root / "app.py"
    target.write_text("safe", encoding="utf-8")
    outside = tmp_path / "private.txt"
    outside.write_text("private", encoding="utf-8")
    original = ws.open_file
    def swapped(relative, *args, **kwargs):
        target.unlink()
        target.symlink_to(outside)
        return original(relative, *args, **kwargs)
    monkeypatch.setattr(ws, "open_file", swapped)
    with pytest.raises(ToolError):
        archive_workspace(ws, tmp_path / "result.zip")


def test_orchestrator_rejects_local_execution(tmp_path):
    router = SimpleNamespace(cfg=SimpleNamespace(sandbox=SimpleNamespace(mode="local")))
    with pytest.raises(ToolError, match="Docker"):
        run_orchestrated("задача", router, tmp_path)
