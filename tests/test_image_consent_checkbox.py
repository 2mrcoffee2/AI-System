"""G.4: проектное согласие снято (решение владельца) — попытка генерации
логируется, а не блокируется отсутствием подтверждения. Исторически здесь
проверялся чекбокс согласия на уровне проекта (agentos/art_consent.py);
модуль удалён, поведение теперь проверяет каждая генерация без него.
"""

from fastapi.testclient import TestClient

from agentos.core.config import Config
from agentos.panel.panel import create_app
from tests.test_art_consent import HEADERS, Comfy


def test_generation_is_not_blocked_by_missing_project_consent(tmp_path):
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

    for project in ("a", "b", None):
        assert generate(project).status_code == 201

    with app.state.worker.store.connection() as db:
        logged = db.execute(
            "SELECT project_id, action FROM project_audit WHERE action='art_generation_requested' ORDER BY id"
        ).fetchall()
    assert [row["project_id"] for row in logged] == ["a", "b", "unassigned"]
    assert all(row["action"] == "art_generation_requested" for row in logged)
