"""Недоступные корни проектов дают диагностический ответ API."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agentos.panel.panel import create_app
from agentos.projects.project import ProjectRegistry
from tests.test_panel_api import FakeRouter

HEADERS = {"Authorization": "Bearer t", "Host": "localhost"}
ERROR = {"code": "project_path_missing",
         "detail": "Папка проекта недоступна: проверьте, что диск подключён и путь существует"}


@pytest.mark.parametrize("mounted", (True, False))
def test_changes_missing_windows_source_can_use_local_copy(tmp_path, monkeypatch, mounted):
    monkeypatch.setattr(Path, "is_mount", lambda _: mounted)
    monkeypatch.setattr(ProjectRegistry, "allowed_roots", lambda _: [Path("/mnt/z")])
    app = create_app(FakeRouter(), tmp_path / "data", token="t")
    store = app.state.worker.store
    work = app.state.worker.data_dir / "projects" / "mirror" / "work"
    work.mkdir(parents=True)
    (work / "example.txt").touch()
    missing = "/mnt/z/agentos-missing-project-path-3c09c4"
    windows = "Z:\\agentos-missing-project-path-3c09c4"
    assert not Path(missing).exists()
    with store.connection() as db:
        db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)",
                   ("mirror", "Зеркало", windows, str(work), "mirror", "confidential", store.now()))
    client = TestClient(app, headers=HEADERS)
    for response in (client.get("/projects/mirror/changes"),
                     client.post("/projects/mirror/changes", json={"digest": "example", "approved": True})):
        assert response.status_code == 404 and response.json() == ERROR
    assert client.get("/projects/mirror/files").json()["entries"] == ["example.txt"]
    overview = client.get("/projects/mirror/overview").json()
    assert overview["sync_code"] == ERROR["code"] and overview["sync_status"] == ERROR["detail"]


def test_missing_direct_root_is_marked_unavailable(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "is_mount", lambda _: True)
    monkeypatch.setattr(ProjectRegistry, "allowed_roots", lambda _: [Path("/mnt/z")])
    app = create_app(FakeRouter(), tmp_path / "data", token="t")
    store = app.state.worker.store
    with store.connection() as db:
        db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)",
                   ("direct", "Прямой", "Z:\\agentos-missing-8bf1", "/mnt/z/agentos-missing-8bf1",
                    "direct", "confidential", store.now()))
    client = TestClient(app, headers=HEADERS)
    files = client.get("/projects/direct/files")
    assert files.status_code == 404 and files.json() == ERROR
    assert client.get("/projects").json()[0]["available"] is False
    status = client.get("/projects/direct/overview").json()
    assert status["sync_code"] == ERROR["code"] and status["sync_status"] == ERROR["detail"]
