"""Проверки допуска, контракта и отмены нейро-пути без моделей."""

import json
from pathlib import Path
from threading import Event

import pytest
from PIL import Image

from agentos.core.config import Config, load_config
from agentos.core.gpu import GpuCoordinator
from agentos.studios.scene import neural_3d
from agentos.studios.scene.neural_3d import (
    Image3DProvider,
    NeuralRegistry,
    NeuralRequest,
    ProviderResult,
)
from agentos.studios.scene.neural_runtime import RunControl
from agentos.tools.base import ToolError


class TestProvider(Image3DProvider):
    __test__ = False
    provider_id = "fixture"
    license_component = "Модель-фикстура"
    license_version = "1"
    model_files = ("fixture.weights",)

    def run(self, request, *, runtime):
        assert request.reference == "reference.png" and request.mime == "image/png"
        assert not runtime.allow_network and runtime.gpu
        with runtime.ws.open_file("raw.glb", "wb") as stream:
            stream.write(b"glTF" + b"\0"*20)
        return ProviderResult(mesh="raw.glb")


def setup_provider(tmp_path):
    weights = tmp_path / "weights"
    weights.mkdir()
    license_file = tmp_path / "license.yaml"
    license_file.write_text(json.dumps({"components": [{
        "component": TestProvider.license_component, "version": "1", "spdx": "MIT", "source": "TEST",
        "commercial_ok": "yes", "verified": True, "checked_on": "2026-12-04", "notes": "fixture", "use": "model",
    }]}, ensure_ascii=False))
    local = {"neural_3d": {"providers": {"fixture": {"enabled": True, "model_dir": str(weights)}}}}
    cfg = Config.model_validate({"roles": {}, **local})
    return NeuralRegistry([TestProvider()], license_path=license_file), cfg, local, weights


def test_all_three_conditions_are_required(tmp_path):
    registry, cfg, local, weights = setup_provider(tmp_path)
    assert registry.readiness("fixture", cfg)[0] == ["config_local", "model_files"]
    cfg.neural_3d.read_local_enablement(local)
    assert registry.readiness("fixture", cfg)[0] == ["model_files"]
    (weights / "fixture.weights").write_bytes(b"test")
    assert registry.readiness("fixture", cfg)[0] == []
    registry.license_path.unlink()
    assert registry.readiness("fixture", cfg)[0] == ["commercial_license"]
    assert all(not row["available"] for row in registry.status(cfg)["providers"])


def test_base_config_cannot_enable_providers(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AGENTOS_CONFIG", raising=False)
    base = tmp_path / "config.yaml"
    base.write_text("roles: {}\nneural_3d:\n  providers:\n    fixture:\n      enabled: true\n")
    assert not load_config().neural_3d.enabled_by_owner("fixture")
    (tmp_path / "config.local.yaml").write_text("neural_3d:\n  providers:\n    fixture:\n      enabled: true\n")
    assert load_config().neural_3d.enabled_by_owner("fixture")
    assert not load_config(base).neural_3d.enabled_by_owner("fixture")


def test_closed_registry_and_control(tmp_path):
    empty = NeuralRegistry()
    cfg = Config(roles={})
    request = NeuralRequest(provider="triposr", reference="ref.png")
    assert empty.status(cfg)["status"] == "unconfigured"
    with pytest.raises(ToolError, match="Не настроено"):
        empty.run(request, tmp_path, cfg, GpuCoordinator(tmp_path))
    with pytest.raises(ValueError):
        ProviderResult(mesh="../model.glb")
    event = Event()
    event.set()
    with pytest.raises(InterruptedError):
        RunControl(20, event).check()
    with pytest.raises(TimeoutError):
        RunControl(0).check()


@pytest.mark.parametrize("profile", ["commercial", "personal"])
def test_pipeline_keeps_only_verified_outputs(tmp_path, monkeypatch, profile):
    registry, cfg, local, weights = setup_provider(tmp_path)
    cfg.neural_3d.providers["fixture"].profile = profile
    local["neural_3d"]["providers"]["fixture"]["profile"] = profile
    cfg.neural_3d.read_local_enablement(local)
    (weights / "fixture.weights").write_bytes(b"test")
    work = tmp_path / "work"
    work.mkdir()
    Image.new("RGB", (32, 32), "white").save(work / "ref.png")

    def finish(self, spec, **_kwargs):
        assert self.ws.resolve(spec.input).is_file()
        for name in neural_3d.FINISH_FILES:
            (self.ws.root / name).write_text("fixture")
        return {"after": {"watertight": True}}

    from agentos.tools.sandbox import ExecResult

    monkeypatch.setattr(neural_3d.CharacterFinishTools, "finish", finish)
    monkeypatch.setattr(neural_3d.NeuralDocker, "run",
                        lambda executor, command, timeout: (
                            Image.new("RGB", (32, 32), "white").save(executor.ws.root / "front.png")
                            or ExecResult(0, "", "")))
    stages = []
    request = NeuralRequest(provider="fixture", reference="ref.png")
    result = registry.run(request, work, cfg, GpuCoordinator(tmp_path),
                          progress=lambda stage, percent: stages.append((stage, percent)))
    location = work / request.request_id
    for name in ("scene-report.json", "scene-manifest.json"):
        assert json.loads((location / name).read_text())["commercial_ok"] == (profile == "commercial")
    assert [stage for stage, _ in stages] == ["waiting_gpu", "inference", "finish", "fidelity", "done"]
    assert result["quality"]["status"] == "not_assessed"
    assert result["fidelity"]["color_delta"] is None
    assert {p.name for p in (Path(work) / request.request_id).iterdir()} == set(result["files"])


def test_personal_profile_is_local_and_does_not_allow_unverified_terms(tmp_path):
    registry, cfg, local, _weights = setup_provider(tmp_path)
    (_weights / "fixture.weights").write_bytes(b"fixture")
    entry = cfg.neural_3d.providers["fixture"]
    entry.profile = "personal"
    cfg.neural_3d.read_local_enablement(local)
    assert "personal_opt_in" in registry.readiness("fixture", cfg)[0]
    local["neural_3d"]["providers"]["fixture"]["profile"] = "personal"
    cfg.neural_3d.read_local_enablement(local)
    source = json.loads(registry.license_path.read_text())
    source["components"][0].update(spdx="CC-BY-NC-4.0", commercial_ok="no")
    registry.license_path.write_text(json.dumps(source))
    assert registry.readiness("fixture", cfg)[0] == []
    usage = registry.usage("fixture", cfg)
    assert usage["commercial_ok"] is False and len(usage["license_reasons"]) == 2
    source["components"][0]["verified"] = False
    registry.license_path.write_text(json.dumps(source))
    assert "commercial_license" in registry.readiness("fixture", cfg)[0]
