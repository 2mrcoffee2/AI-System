"""Управление проектами и граница внутренней папки Agent-OS."""

import pytest
from fastapi.testclient import TestClient

from agentos.panel.panel import create_app
from tests.test_panel_api import FakeRouter

HEADERS = {"Authorization": "Bearer t", "Host": "localhost"}


@pytest.mark.security
def test_project_management_preserves_windows_and_checks_activity(tmp_path):
    app = create_app(FakeRouter(), tmp_path / "data", token="t")
    client = TestClient(app, headers=HEADERS)
    worker = app.state.worker
    windows = tmp_path / "windows"
    windows.mkdir()
    (windows / "keep.txt").write_text("сохранить", encoding="utf-8")
    internal = worker.data_dir / "projects" / "p"
    internal.mkdir(parents=True)
    (internal / "copy.txt").touch()
    with worker.store.connection() as db:
        db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)",
                   ("p", "Первое имя", "D:\\Projects\\p", str(windows), "direct", "confidential", worker.store.now()))
    edit = {"name": "Новое имя", "description": "Описание", "stack": "node", "mode_sync": "direct", "privacy": "open"}
    assert client.patch("/projects/p", json=edit).status_code == 403
    assert client.patch("/projects/p", json={**edit, "confirm_open": True}).json()["stack"] == "node"
    assert client.patch("/projects/p", json={**edit, "windows_path": "C:\\other"}).status_code == 422
    assert client.request("DELETE", "/projects/foreign", json={"name": edit["name"]}).status_code == 404
    task = worker.enqueue("Код", "", "p", "code", {})
    assert client.request("DELETE", "/projects/p", json={"name": edit["name"]}).status_code == 409
    assert client.post("/projects/p/archive").status_code == 409
    assert client.put("/projects/p/ui-state/code", json={"code-request": "черновик"}).status_code == 200
    assert worker.store.transition(task, "cancelled")
    assert client.post("/projects/p/archive").json()["archived"] == 1
    assert client.get("/projects").json() == []
    assert client.post("/projects/p/restore").json()["archived"] == 0
    assert client.request("DELETE", "/projects/p", json={"name": "другое"}).status_code == 403
    for _ in range(2):
        assert client.request("DELETE", "/projects/p", json={"name": edit["name"]}).status_code == 200
    assert (windows / "keep.txt").read_text(encoding="utf-8") == "сохранить"
    assert not internal.exists()
    with worker.store.connection() as db:
        assert not db.execute("SELECT 1 FROM project_ui_state").fetchone()
        assert not db.execute("SELECT 1 FROM tasks").fetchone()
        assert [r["action"] for r in db.execute("SELECT action FROM project_audit")] == [
            "privacy_changed", "project_updated", "project_archived", "project_restored", "project_deleted",
        ]


def test_overview_exposes_project_local_counts_and_empty_state(tmp_path):
    app = create_app(FakeRouter(), tmp_path, token="t")
    client = TestClient(app, headers=HEADERS)
    worker = app.state.worker
    with worker.store.connection() as db:
        for identifier in ("a", "b"):
            db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)",
                       (identifier, identifier, identifier, str(tmp_path), "direct", "confidential", worker.store.now()))
    task = worker.enqueue("Кадр", "", "a", "image", {})
    worker.store.transition(task, "running")
    worker.store.transition(task, "done")
    a = client.get("/projects/a/overview").json()
    b = client.get("/projects/b/overview").json()
    assert a["counts"] == {"tasks": 1, "images": 1}
    assert a["recent"][0]["id"] == task and a["activity_at"]
    assert b["recent"] == [] and b["activity_at"] is None
    assert b["counts"] == {"tasks": 0, "images": 0}
    assert client.get("/projects/foreign/overview").status_code == 404


@pytest.mark.security
def test_pending_mirror_changes_block_delete_and_switch(tmp_path, monkeypatch):
    from agentos.projects.project import ProjectRegistry
    from agentos.projects.project_sync import ProjectSync

    app = create_app(FakeRouter(), tmp_path / "data", token="t")
    client = TestClient(app, headers=HEADERS)
    worker = app.state.worker
    source = tmp_path / "windows"
    source.mkdir()
    (source / "keep.txt").write_text("исходник", encoding="utf-8")
    folder = worker.data_dir / "projects" / "p"
    work = folder / "work"
    ProjectSync(source, work, folder).sync_in()
    monkeypatch.setattr("agentos.panel.project_admin.to_wsl_path", lambda *args, **kwargs: source)
    monkeypatch.setattr(ProjectRegistry, "allowed_roots", lambda _: [tmp_path])
    with worker.store.connection() as db:
        db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)",
                   ("p", "Проект", "D:\\project", str(work), "mirror", "confidential", worker.store.now()))
    (work / "keep.txt").write_text("неподтверждённая правка", encoding="utf-8")
    assert client.request("DELETE", "/projects/p", json={"name": "Проект"}).status_code == 409
    edit = {"name": "Проект", "mode_sync": "direct", "privacy": "confidential", "confirm_sync": True}
    assert client.patch("/projects/p", json=edit).status_code == 409
    assert (source / "keep.txt").read_text(encoding="utf-8") == "исходник"
    assert (work / "keep.txt").read_text(encoding="utf-8") == "неподтверждённая правка"
