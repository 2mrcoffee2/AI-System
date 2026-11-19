"""fix-consent: подтверждение проекта без нативных диалогов, без inline-обработчиков, раздельно по проектам.

Причина дефекта: кнопка «Подтвердить для проекта» начиналась с `if (!confirm(...)) return;`.
В браузерах и встроенных панелях, где диалоги подавлены, confirm() сразу возвращает false —
запрос не уходил, ошибки не было, плашка не менялась. Поведение в браузере проверяет
tests/e2e/panel_smoke.cjs (Enter, пробел, один запрос, перезагрузка, отзыв, два проекта).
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


def test_consent_banner_uses_no_native_dialog_and_is_keyboard_accessible():
    text = (STATIC / "image.js").read_text(encoding="utf-8")
    body = function_body(text, "renderConsent")
    assert "confirm(" not in body and "prompt(" not in body and "alert(" not in body
    # Одна кнопка с доступным именем (текст), type=button — Enter и пробел срабатывают нативно.
    assert body.count("text: 'Подтвердить для проекта'") == 1 and "type: 'button'" in body
    assert "'aria-describedby': 'image-consent-text'" in body
    # Отметка согласия связана с подписью; ошибка — в самой плашке (role=alert).
    assert "el('label', {class: 'check', for: 'image-consent-agree'}" in body
    assert "role: 'alert'" in text and "Подтверждение не сохранено: " in body
    # Нет старого флажка в форме и дублирующихся id подтверждения.
    joined = "\n".join(path.read_text(encoding="utf-8") for path in sources())
    assert "image-adult" not in joined and "adult_fictional" not in joined
    for identifier in ("image-consent", "image-consent-agree", "image-consent-confirm", "image-consent-error"):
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
