"""Загрузка локальной конфигурации без изменения явных путей."""

import pytest
from pydantic import ValidationError

from agentos.core.config import StatusCfg, load_config


def test_local_overlay_and_explicit_config_precedence(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AGENTOS_CONFIG", raising=False)
    base = tmp_path / "config.yaml"
    base.write_text(
        "roles: {fast: {model: base, num_ctx: 4096}}\n"
        "comfyui: {enabled: false, timeout_s: 120}\n"
        "telegram: {enabled: true, owner_id: 12}\n"
        "projects: {allowed_roots: ['C:/Projects']}\n",
        encoding="utf-8",
    )
    assert not load_config().comfyui.enabled
    (tmp_path / "config.local.yaml").write_text(
        "roles: {fast: {temperature: 0.4}}\n"
        "comfyui: {enabled: true}\n"
        "telegram: {polling: true}\n"
        "video: {worker_python: /opt/voice/bin/python}\n"
        "images: {prompt_writer_role: small}\n"
        "projects: {allowed_roots: []}\n",
        encoding="utf-8",
    )
    cfg = load_config()
    assert cfg.comfyui.enabled and cfg.comfyui.timeout_s == 120
    assert cfg.telegram.enabled and cfg.telegram.polling and cfg.telegram.owner_id == 12
    assert cfg.roles["fast"].model == "base" and cfg.roles["fast"].temperature == 0.4
    assert cfg.roles["fast"].num_ctx == 4096 and cfg.projects.allowed_roots == []
    assert cfg.video.worker_python == "/opt/voice/bin/python"
    assert cfg.images.prompt_writer_role == "small"
    env_file = tmp_path / "alternative.yaml"
    env_file.write_text("roles: {fast: {model: alternative}}\n", encoding="utf-8")
    monkeypatch.setenv("AGENTOS_CONFIG", str(env_file))
    assert load_config().roles["fast"].model == "alternative"
    assert not load_config().comfyui.enabled
    assert load_config(base).roles["fast"].model == "base"
    assert not load_config(base).telegram.polling


def test_status_section_defaults_and_bounds(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AGENTOS_CONFIG", raising=False)
    (tmp_path / "config.yaml").write_text("roles: {}\n", encoding="utf-8")
    assert load_config().status.timeout_s == 8 and load_config().status.ttl_s == 60
    (tmp_path / "config.local.yaml").write_text(
        "status: {timeout_s: 5, ttl_s: 30}\n", encoding="utf-8",
    )
    cfg = load_config()
    assert cfg.status.timeout_s == 5 and cfg.status.ttl_s == 30
    for field, bad in (("timeout_s", 0), ("timeout_s", 61), ("ttl_s", 0), ("ttl_s", 601)):
        with pytest.raises(ValidationError):
            StatusCfg.model_validate({field: bad})


@pytest.mark.parametrize("value", ["bad: [hidden-value\n", "[hidden-value]\n",
                                    "comfyui: {enabled: hidden-value}\n"])
def test_invalid_local_config_identifies_file_without_values(tmp_path, monkeypatch, value):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AGENTOS_CONFIG", raising=False)
    (tmp_path / "config.yaml").write_text("roles: {}\n", encoding="utf-8")
    local = tmp_path / "config.local.yaml"
    local.write_text(value, encoding="utf-8")
    with pytest.raises(ValueError, match="config.local.yaml") as error:
        load_config()
    assert "hidden-value" not in str(error.value)
