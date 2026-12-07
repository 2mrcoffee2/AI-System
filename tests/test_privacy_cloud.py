import json

import httpx
import pytest

from agentos.core.config import load_config
from agentos.core.privacy import scan
from agentos.integrations.cloud import CloudBlocked, ask_cloud
from agentos.projects.project import PROJECT_FILE, load_project


# ---------- privacy ----------
@pytest.mark.parametrize("text,kind", [
    ("ключ AIza" + "a" * 35, "ключ Google API"),
    ("sk-" + "x" * 30, "ключ sk-…"),
    ("password = hunter2222", "секрет в присваивании"),
    ("пиши на ivan@corp.com", "e-mail"),
    ("сервер 192.168.1.10", "IP-адрес"),
    ("файл C:\\Users\\ivan\\proj\\a.py", "путь с именем пользователя"),
    ("-----BEGIN RSA PRIVATE KEY-----", "приватный ключ"),
])
def test_scan_detects(text, kind):
    assert kind in {f.kind for f in scan(text)}


def test_scan_clean_text():
    assert scan("Напиши функцию дедупликации списка с сохранением порядка") == []


def test_scan_sensitive_terms_case_insensitive_and_masked():
    f = scan("это для project-phoenix", ["Project-Phoenix"])
    assert [x.kind for x in f] == ["запретное слово из config.yaml"]
    assert "phoenix" not in f[0].snippet.lower()


# ---------- project ----------
def test_project_defaults_to_confidential(cfg, tmp_path):
    assert load_project(tmp_path, cfg).mode == "confidential"


def test_project_open_and_garbage_value(cfg, tmp_path):
    (tmp_path / PROJECT_FILE).write_text("mode: open\n", encoding="utf-8")
    assert load_project(tmp_path, cfg).is_open
    (tmp_path / PROJECT_FILE).write_text("mode: whatever\n", encoding="utf-8")
    assert load_project(tmp_path, cfg).mode == "confidential"


# ---------- cloud ----------
def open_project(cfg, tmp_path):
    d = tmp_path / "proj"
    d.mkdir()
    (d / PROJECT_FILE).write_text("mode: open\n", encoding="utf-8")
    return load_project(d, cfg)


def audit(cfg):
    p = cfg.root / cfg.audit_log
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


class Net:
    """Поддельная сеть: считает обращения."""

    def __init__(self, answer="готовый код"):
        self.calls, self.answer = [], answer

    def client(self):
        def handler(req):
            self.calls.append(json.loads(req.content))
            assert req.headers["authorization"] == "Bearer k-test"
            return httpx.Response(200, json={"choices": [{"message": {"content": self.answer}}]})
        return httpx.Client(transport=httpx.MockTransport(handler))


def test_cloud_happy_path_and_audit(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_CLOUD_KEY", "k-test")
    net, shown = Net(), []
    out = ask_cloud(cfg, open_project(cfg, tmp_path), "Напиши функцию merge_sort",
                    confirm=lambda t: shown.append(t) or True, client=net.client())
    assert out == "готовый код"
    assert shown == ["Напиши функцию merge_sort"]            # вы видели ровно этот текст
    assert net.calls[0]["messages"] == [{"role": "user", "content": "Напиши функцию merge_sort"}]
    assert net.calls[0]["model"] == "cloud-m"
    assert [r["event"] for r in audit(cfg)] == ["sent", "ok"]
    assert "merge_sort" not in json.dumps(audit(cfg))        # в журнале хеш, а не текст


def test_cloud_disabled(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_CLOUD_KEY", "k-test")
    cfg.cloud.enabled = False
    net = Net()
    with pytest.raises(CloudBlocked, match="выключено"):
        ask_cloud(cfg, open_project(cfg, tmp_path), "x", confirm=lambda t: True, client=net.client())
    assert net.calls == []
    assert audit(cfg)[0]["event"] == "blocked"


def test_cloud_blocked_for_confidential_project(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_CLOUD_KEY", "k-test")
    net = Net()
    conf = load_project(tmp_path, cfg)
    with pytest.raises(CloudBlocked, match="закрыто"):
        ask_cloud(cfg, conf, "x", confirm=lambda t: True, client=net.client())
    assert net.calls == []


def test_cloud_requires_key(cfg, tmp_path, monkeypatch):
    monkeypatch.delenv("TEST_CLOUD_KEY", raising=False)
    net = Net()
    with pytest.raises(CloudBlocked, match="ключ"):
        ask_cloud(cfg, open_project(cfg, tmp_path), "x", confirm=lambda t: True, client=net.client())
    assert net.calls == []


@pytest.mark.parametrize("prompt", [
    "используй password = hunter2222",
    "это модуль Project-Phoenix",
    "почта ivan@corp.com",
])
def test_cloud_blocks_sensitive_text_even_if_user_would_confirm(cfg, tmp_path, monkeypatch, prompt):
    monkeypatch.setenv("TEST_CLOUD_KEY", "k-test")
    net, asked = Net(), []
    with pytest.raises(CloudBlocked, match="запрещённое"):
        ask_cloud(cfg, open_project(cfg, tmp_path), prompt,
                  confirm=lambda t: asked.append(t) or True, client=net.client())
    assert net.calls == [] and asked == []                   # до подтверждения даже не дошло


def test_cloud_declined_by_user(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_CLOUD_KEY", "k-test")
    net = Net()
    with pytest.raises(CloudBlocked, match="отклонили"):
        ask_cloud(cfg, open_project(cfg, tmp_path), "безобидный запрос",
                  confirm=lambda t: False, client=net.client())
    assert net.calls == []
    assert audit(cfg)[-1]["event"] == "declined"


def test_cloud_http_error_is_reported(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_CLOUD_KEY", "k-test")
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(429, text="quota")))
    with pytest.raises(Exception, match="429"):
        ask_cloud(cfg, open_project(cfg, tmp_path), "ok", confirm=lambda t: True, client=client)
    assert audit(cfg)[-1]["event"] == "error"


# ---------- config ----------
def test_load_real_config_and_dotenv(tmp_path, monkeypatch):
    (tmp_path / "config.yaml").write_text(
        "roles:\n  fast:\n    model: m\n", encoding="utf-8")
    (tmp_path / ".env").write_text("TEST_DOTENV_KEY=abc\n", encoding="utf-8")
    monkeypatch.delenv("TEST_DOTENV_KEY", raising=False)
    cfg = load_config(tmp_path / "config.yaml")
    assert cfg.roles["fast"].num_ctx == 8192
    assert cfg.cloud.enabled is False                        # облако выключено по умолчанию
    assert cfg.projects.default_mode == "confidential"
    import os
    assert os.environ["TEST_DOTENV_KEY"] == "abc"
    monkeypatch.delenv("TEST_DOTENV_KEY", raising=False)


def test_shipped_config_is_valid():
    from pathlib import Path
    cfg = load_config(Path(__file__).resolve().parent.parent / "config.yaml")
    assert {"fast", "coder", "heavy", "small", "embed"} <= set(cfg.roles)
    assert cfg.cloud.enabled is False


def test_local_config_can_enable_cloud_without_changing_shipped_default(tmp_path, monkeypatch):
    from pathlib import Path
    local = tmp_path / "config.local.yaml"
    local.write_text("roles:\n  fast:\n    model: m\ncloud:\n  enabled: true\n", encoding="utf-8")
    monkeypatch.setenv("AGENTOS_CONFIG", str(local))
    assert load_config().cloud.enabled is True
    assert load_config(Path(__file__).resolve().parent.parent / "config.yaml").cloud.enabled is False
