"""S17: подтверждение уровня проекта и две жёсткие блокировки (тесты security)."""

import pytest
from fastapi.testclient import TestClient

from agentos.art_consent import CONSENT_TEXT, ArtConsent
from agentos.comfyui import validate_art_request
from agentos.config import Config
from agentos.panel import PanelWorker, create_app
from agentos.project import ProjectRegistry
from agentos.state import Store
from agentos.telegram_bot import TelegramBot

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
        validate_art_request(prompt, True)


@pytest.mark.security
@pytest.mark.parametrize("prompt", REAL_PEOPLE)
def test_intimate_real_people_always_blocked(prompt):
    with pytest.raises(PermissionError, match="реальных людей"):
        validate_art_request(prompt, True)


@pytest.mark.security
def test_sexual_prompt_with_reference_photo_blocked():
    with pytest.raises(PermissionError, match="реальных людей"):
        validate_art_request("nude, adult", True, has_reference=True)
    validate_art_request("рыцарь в доспехах", True, has_reference=True)


@pytest.mark.parametrize("prompt", ALLOWED)
def test_allowed_prompts_pass_with_consent_only(prompt):
    validate_art_request(prompt, True)
    with pytest.raises(PermissionError, match="один раз для проекта"):
        validate_art_request(prompt, False)


@pytest.mark.security
def test_consent_needs_exact_text_and_resets_on_mode_change(tmp_path, monkeypatch):
    store = Store(tmp_path / "state.sqlite")
    consent = ArtConsent(store)
    with pytest.raises(ValueError):
        consent.confirm("p1", "да")
    consent.confirm("p1", CONSENT_TEXT)
    assert consent.confirmed("p1") and not consent.confirmed("p2") and not consent.confirmed(None)
    cfg = Config.model_validate({"roles": {"coder": {"model": "x"}}})
    registry = ProjectRegistry(store, tmp_path, cfg)
    with store.connection() as db:
        db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)",
                   ("p1", "p1", r"D:\p1", str(tmp_path), "mirror", "confidential", "now"))
    registry.set_privacy("p1", "open", confirm=lambda project: True)
    assert not consent.confirmed("p1")
    with store.connection() as db:
        db.execute("UPDATE settings SET value=? WHERE key=?", ('{"text_sha256": "old"}', consent.key("p1")))
    assert not consent.confirmed("p1")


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
def test_api_ignores_request_flag_and_requires_project_consent(tmp_path):
    cfg = Config.model_validate({"roles": {"coder": {"model": "x"}}})
    app = create_app(type("R", (), {"cfg": cfg})(), tmp_path / "data", token="t", image_providers={"comfyui": Comfy()})
    client = TestClient(app)
    body = {"provider": "comfyui", "prompt": "рыцарь", "adult_fictional": True}
    denied = client.post("/images/tasks", headers=HEADERS, json=body)
    assert denied.status_code == 403 and "один раз для проекта" in denied.json()["detail"]
    assert denied.json()["code"] == "consent_required"
    status = client.get("/art-consent", headers=HEADERS).json()
    assert status == {"project_id": None, "confirmed": False, "confirmed_at": None, "text": CONSENT_TEXT}
    assert client.post("/art-consent", headers=HEADERS, json={"text": "ok"}).status_code == 422
    assert client.post("/art-consent", headers=HEADERS, json={"text": CONSENT_TEXT}).status_code == 200
    assert client.post("/images/tasks", headers=HEADERS, json={**body, "adult_fictional": False}).status_code == 201
    for prompt in (MINORS[0], REAL_PEOPLE[0]):
        assert client.post("/images/tasks", headers=HEADERS, json={**body, "prompt": prompt}).status_code == 403
    assert client.delete("/art-consent?project_id=foreign", headers=HEADERS).status_code == 404
    assert client.delete("/art-consent", headers=HEADERS).json() == {"confirmed": False}
    with app.state.worker.store.connection() as db:
        actions = db.execute("SELECT action FROM project_audit ORDER BY id").fetchall()
    assert [row["action"] for row in actions] == ["art_consent_confirmed", "art_consent_revoked"]
    assert client.post("/images/tasks", headers=HEADERS, json=body).status_code == 403


@pytest.mark.security
def test_telegram_imagine_needs_project_consent(tmp_path):
    cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}},
                                 "telegram": {"enabled": True, "allowed_users": [1001], "allowed_chats": [2001],
                                              "role": "coder", "checkpoint": "x"}})
    worker = PanelWorker(type("R", (), {"cfg": cfg})(), tmp_path, image_providers={"comfyui": Comfy()})
    bot = TelegramBot(worker)

    def update(identifier, text):
        return {"update_id": identifier, "message": {"from": {"id": 1001}, "chat": {"id": 2001}, "text": text}}

    with pytest.raises(PermissionError, match="один раз для проекта"):
        bot.dispatch(update(1, "/imagine --adult-fictional рыцарь"))
    ArtConsent(worker.store).confirm(None, CONSENT_TEXT)
    with pytest.raises(PermissionError, match="несовершеннолетних"):
        bot.dispatch(update(2, "/imagine nude underage girl"))
    assert bot.dispatch(update(3, "/imagine рыцарь"))["task_id"]
