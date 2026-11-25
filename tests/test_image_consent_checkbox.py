"""Состояние согласия, которым пользуется чекбокс в панели."""

from fastapi.testclient import TestClient

from agentos.art_consent import CONSENT_TEXT
from agentos.config import Config
from agentos.panel import create_app
from tests.test_art_consent import HEADERS, Comfy


def test_checkbox_consent_applies_only_to_the_selected_project(tmp_path):
    cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}}})
    app = create_app(type("Router", (), {"cfg": cfg})(), tmp_path / "data", token="t",
                     image_providers={"comfyui": Comfy()})
    with app.state.worker.store.connection() as db:
        db.executemany("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)", [
            (key, key, f"D:\\{key}", str(tmp_path / key), "mirror", "confidential", "now") for key in ("a", "b")
        ])
    client = TestClient(app)

    def generate(project):
        return client.post("/images/tasks", headers=HEADERS,
                           json={"project_id": project, "provider": "comfyui", "prompt": "adult knight"})

    def assert_denied(project):
        response = generate(project)
        assert response.status_code == 403 and response.json()["code"] == "consent_required"

    assert_denied("a")
    response = client.post("/art-consent", headers=HEADERS, json={"project_id": "a", "text": CONSENT_TEXT})
    assert response.status_code == 200 and response.json()["confirmed"]
    assert generate("a").status_code == 201
    assert_denied("b")
    assert client.get("/art-consent?project_id=a", headers=HEADERS).json()["confirmed"]
    assert not client.get("/art-consent?project_id=b", headers=HEADERS).json()["confirmed"]
    assert client.delete("/art-consent?project_id=a", headers=HEADERS).json() == {"confirmed": False}
    assert_denied("a")
