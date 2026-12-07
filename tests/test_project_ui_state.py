"""Черновики принадлежат проекту и удаляются вместе с ним."""

from types import SimpleNamespace

from fastapi.testclient import TestClient

from agentos.core.config import Config
from agentos.panel.panel import create_app

HEADERS = {"Host": "localhost", "Authorization": "Bearer t"}


def test_project_drafts_are_scoped_and_deleted(tmp_path):
    config = Config.model_validate({"roles": {"coder": {"model": "fake"}}})
    app = create_app(SimpleNamespace(cfg=config), tmp_path, token="t")
    store = app.state.worker.store
    with store.connection() as db:
        for project in ("a", "b"):
            db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)",
                       (project, project, project, project, "mirror", "confidential", store.now()))
        task = store.insert_task(db, "текст", "", "a", "code")
    client = TestClient(app, headers=HEADERS)
    values = {"code-request": "черновик", "taskId": task, "tab": "journal", "scroll": 155}
    assert client.put("/projects/a/ui-state/code", json=values).status_code == 200
    assert client.put("/projects/a/ui-state/image", json={"image-description": "маяк"}).status_code == 200
    assert client.get("/projects/b/ui-state").json() == {}
    assert client.put("/projects/b/ui-state/code", json=values).status_code == 404
    assert client.get("/projects/unrelated/ui-state").status_code == 404
    assert client.put("/projects/unrelated/ui-state/code", json=values).status_code == 404
    assert client.put("/projects/a/ui-state/code", json={"code-request": [1]}).status_code == 422
    assert client.get("/projects/a/ui-state").json() == {"code": values, "image": {"image-description": "маяк"}}
    with store.connection() as db:
        db.execute("DELETE FROM projects WHERE id='a'")
        assert db.execute("SELECT COUNT(*) FROM project_ui_state").fetchone()[0] == 0
