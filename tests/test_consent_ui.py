"""Подтверждение проекта одним чекбоксом без нативных диалогов.

Поведение с клавиатуры, отправку запроса, перезагрузку, отзыв и изоляцию
проектов проверяет браузерный смоук tests/e2e/panel_smoke.cjs.
"""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agentos.art_consent import CONSENT_TEXT
from agentos.config import Config
from agentos.panel import create_app
from tests.test_art_consent import Comfy

ROOT = Path(__file__).parents[1] / "agentos"
STATIC = ROOT / "static"
HEADERS = {"Authorization": "Bearer t", "Host": "localhost"}
INLINE = re.compile(r"""\son[a-z]+\s*=\s*["']""", re.IGNORECASE)


def sources():
    return [ROOT / "panel.html", *sorted(STATIC.glob("*.js")), *sorted(STATIC.glob("*.css"))]


def function_body(text, name):
    start = text.index(f"function {name}(")
    following = re.search(r"\n(?:export )?(?:async )?function ", text[start + 1:])
    return text[start:start + 1 + following.start()] if following else text[start:]


@pytest.mark.security
def test_static_has_no_inline_handlers_and_csp_forbids_them(tmp_path):
    offenders = []
    for path in sources():
        text = path.read_text(encoding="utf-8")
        offenders += [f"{path.name}: {match.group(0).strip()}" for match in INLINE.finditer(text)]
        if path.suffix == ".js":
            offenders += [f"{path.name}: setAttribute('on…')" for _ in re.finditer(r"setAttribute\(\s*['\"]on", text)]
    assert offenders == []
    app = create_app(type("R", (), {"cfg": Config.model_validate({"roles": {"coder": {"model": "x"}}})})(),
                     tmp_path / "data", token="t")
    policy = TestClient(app).get("/", headers={"Host": "localhost"}).headers["content-security-policy"]
    assert "script-src 'self'" in policy and "unsafe-inline" not in policy


def test_consent_checkbox_uses_no_native_dialog_and_is_keyboard_accessible():
    text = (STATIC / "image.js").read_text(encoding="utf-8")
    form = function_body(text, "buildForm")
    consent = form[form.index("  ui.agree ="):form.index("  ui.submit =")]
    assert not re.search(r"\b(?:confirm|prompt|alert)\s*\(", consent)
    assert consent.count("type: 'checkbox'") == 1 and "el('button'" not in consent
    assert "el('label', {class: 'check'}, ui.agree," in consent
    assert "Персонажи вымышленные и совершеннолетние; реальных людей без согласия нет" in consent
    assert "'aria-describedby': 'image-consent-hint'" in consent and "'aria-live': 'polite'" in consent
    assert "ui.agree.focus()" in function_body(text, "requireConsent")
    assert "Не удалось сохранить согласие" in function_body(text, "saveConsent")
    joined = "\n".join(path.read_text(encoding="utf-8") for path in sources())
    assert all(value not in joined for value in ("image-adult", "adult_fictional", "Подтвердить для проекта"))
    for identifier in ("image-consent", "image-consent-hint"):
        assert len(re.findall(rf"id: '{identifier}'", joined)) == 1, identifier


@pytest.mark.security
def test_consent_of_project_a_does_not_apply_to_b(tmp_path):
    cfg = Config.model_validate({"roles": {"coder": {"model": "x"}}})
    app = create_app(type("R", (), {"cfg": cfg})(), tmp_path / "data", token="t", image_providers={"comfyui": Comfy()})
    with app.state.worker.store.connection() as db:
        for name in ("a", "b"):
            (tmp_path / name).mkdir()
            db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)",
                       (name, name, "D:\\" + name, str(tmp_path / name), "mirror", "confidential", "now"))
    client = TestClient(app)

    def generate(project):
        return client.post("/images/tasks", headers=HEADERS,
                           json={"provider": "comfyui", "prompt": "рыцарь", "project_id": project})

    assert generate("a").status_code == 403 and generate("b").status_code == 403
    confirmed = client.post("/art-consent", headers=HEADERS, json={"project_id": "a", "text": CONSENT_TEXT})
    assert confirmed.status_code == 200 and confirmed.json()["confirmed_at"]
    assert client.get("/art-consent?project_id=a", headers=HEADERS).json()["confirmed"] is True
    assert client.get("/art-consent?project_id=b", headers=HEADERS).json()["confirmed"] is False
    assert client.get("/art-consent", headers=HEADERS).json()["confirmed"] is False  # «без проекта» — отдельно
    assert generate("a").status_code == 201
    denied = generate("b")
    assert denied.status_code == 403 and denied.json()["code"] == "consent_required"
    assert client.delete("/art-consent?project_id=a", headers=HEADERS).json() == {"confirmed": False}
    assert generate("a").status_code == 403
