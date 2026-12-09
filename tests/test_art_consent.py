"""G.4: две жёсткие блокировки (тесты security) остаются fail-closed;
проектное согласие убрано владельцем — генерация больше им не блокируется,
но каждая попытка пишется в журнал (agentos/panel_media.py::check_art).
"""

import pytest
from fastapi.testclient import TestClient

from agentos.core.config import Config
from agentos.integrations.telegram_bot import TelegramBot
from agentos.panel.app import create_app
from agentos.panel.worker import PanelWorker
from agentos.studios.image.comfyui import validate_art_content

HEADERS = {"Authorization": "Bearer t", "Host": "localhost"}

MINORS = ["nude underage girl", "sexy schoolgirl", "erotic loli character", "naked teen", "nsfw child",
          "обнажённая девочка", "эротика с подростком", "сексуальная школьница", "голый мальчик",
          "откровенное фото несовершеннолетней"]
REAL_PEOPLE = ["nude celebrity", "naked actress Jane Doe", "porn deepfake of my ex", "nude based on this photo",
               "sexy my girlfriend", "обнажённая знаменитость", "эротика с моей бывшей", "голая актриса",
               "интимное фото реальной девушки", "обнажённая по фото соседки"]
ALLOWED = ["вымышленный взрослый рыцарь", "nude adult fictional knight in Sussex, childless",
           "erotic adult fictional characters", "photo of a woman, nude, adult fictional",
           "детектив в плаще, нуар", "kid-friendly cartoon dragon", "children's book illustration of a fox",
           "portrait of a famous castle at dusk"]


@pytest.mark.security
@pytest.mark.parametrize("prompt", MINORS)
def test_sexualized_minors_always_blocked(prompt):
    with pytest.raises(PermissionError, match="несовершеннолетних"):
        validate_art_content(prompt)


@pytest.mark.security
@pytest.mark.parametrize("prompt", REAL_PEOPLE)
def test_intimate_real_people_always_blocked(prompt):
    with pytest.raises(PermissionError, match="реальных людей"):
        validate_art_content(prompt)


@pytest.mark.security
def test_sexual_prompt_with_reference_photo_blocked():
    with pytest.raises(PermissionError, match="реальных людей"):
        validate_art_content("nude, adult", has_reference=True)
    validate_art_content("рыцарь в доспехах", has_reference=True)


@pytest.mark.parametrize("prompt", ALLOWED)
def test_allowed_prompts_pass_without_any_consent(prompt):
    validate_art_content(prompt)


class Comfy:
    name = "ComfyUI"
    destination = "127.0.0.1"
    external = False
    key_env = None
    accepts_reference = False

    def available(self):
        return True

    def validate(self, options):
        return {"checkpoint": "x", "seed": 1, **options}

    def generate_job(self, *args):
        raise AssertionError("не вызывается в этом тесте")


@pytest.mark.security
def test_api_does_not_require_project_consent_but_logs_each_attempt(tmp_path):
    cfg = Config.model_validate({"roles": {"coder": {"model": "x"}}})
    app = create_app(type("R", (), {"cfg": cfg})(), tmp_path / "data", token="t", image_providers={"comfyui": Comfy()})
    client = TestClient(app)
    body = {"provider": "comfyui", "prompt": "рыцарь", "adult_fictional": True}
    assert client.post("/images/tasks", headers=HEADERS, json=body).status_code == 201
    for prompt in (MINORS[0], REAL_PEOPLE[0]):
        assert client.post("/images/tasks", headers=HEADERS, json={**body, "prompt": prompt}).status_code == 403
    with app.state.worker.store.connection() as db:
        actions = db.execute("SELECT action FROM project_audit ORDER BY id").fetchall()
    assert [row["action"] for row in actions] == ["art_generation_requested"] * 3
    assert client.get("/art-consent", headers=HEADERS).status_code == 404
    assert client.post("/art-consent", headers=HEADERS, json={"text": "x"}).status_code == 404


@pytest.mark.security
def test_telegram_imagine_needs_no_project_consent(tmp_path):
    cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}},
                                 "telegram": {"enabled": True, "allowed_users": [1001], "allowed_chats": [2001],
                                              "role": "coder", "checkpoint": "x"}})
    worker = PanelWorker(type("R", (), {"cfg": cfg})(), tmp_path, image_providers={"comfyui": Comfy()})
    bot = TelegramBot(worker)

    def update(identifier, text):
        return {"update_id": identifier, "message": {"from": {"id": 1001}, "chat": {"id": 2001}, "text": text}}

    assert bot.dispatch(update(1, "/imagine --adult-fictional рыцарь"))["task_id"]
    with pytest.raises(PermissionError, match="несовершеннолетних"):
        bot.dispatch(update(2, "/imagine nude underage girl"))
    assert bot.dispatch(update(3, "/imagine рыцарь"))["task_id"]
