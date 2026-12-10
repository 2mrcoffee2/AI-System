"""Лицензионный допуск Step1X и контракт с процессом контейнера."""

import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest

from agentos.core.config import Config, load_config
from agentos.core.gpu import GpuCoordinator
from agentos.studios.scene import neural_3d, step1x_gate
from agentos.studios.scene.neural_3d import (
    NeuralRegistry,
    NeuralRequest,
    Step1X3DProvider,
)
from agentos.studios.scene.neural_runtime import NeuralDocker, RunControl
from agentos.tools.base import ToolError
from agentos.tools.workspace import Workspace

REVISION = "a" * 40
IMAGE = "sha256:" + "b" * 64


def setup_gate(tmp_path, verdict="yellow", dependency_license="MIT"):
    entries = [
        (step1x_gate.WEIGHTS_COMPONENT, step1x_gate.WEIGHTS_REVISION, "model", "Apache-2.0"),
        (step1x_gate.CODE_COMPONENT, REVISION, "bundled", "Apache-2.0"),
        ("dependency", "1", "bundled", dependency_license),
    ]
    audit = step1x_gate.GeometryAudit(
        verdict=verdict, code_revision=REVISION, weights_revision=step1x_gate.WEIGHTS_REVISION,
        components=[{"name": name, "version": version, "use": use} for name, version, use, _ in entries],
    )
    gate = tmp_path / "gate.md"
    gate.write_text("```yaml\n" + json.dumps({"step1x_geometry": audit.model_dump()}) + "\n```\n",
                    encoding="utf-8")
    registry_path = tmp_path / "licenses.yaml"
    registry_path.write_text(json.dumps({"components": [{
        "component": name, "version": version, "use": use, "spdx": spdx, "source": "fixture",
        "notes": "fixture", "checked_on": "2026-12-04", "commercial_ok": "yes", "verified": True,
    } for name, version, use, spdx in entries]}), encoding="utf-8")
    registry = NeuralRegistry([Step1X3DProvider()], license_path=registry_path, step1x_gate_path=gate)
    return registry, audit


def fixture_setup(tmp_path, monkeypatch):
    tree = tmp_path / step1x_gate.GEOMETRY_DIR
    tree.mkdir()
    files = {"model_index.json": b"{}", "model.safetensors": b"fixture"}
    digests = {"model_index.json": hashlib.sha1(b"blob 2\0{}", usedforsecurity=False).hexdigest(),
               "model.safetensors": hashlib.sha256(files["model.safetensors"]).hexdigest()}
    monkeypatch.setattr(step1x_gate, "WEIGHT_FILES", {name: (len(data), digests[name]) for name, data in files.items()})
    for name, data in files.items():
        (tree / name).write_bytes(data)
    return tree


def test_yellow_requires_exact_owner_approval_and_ready_image(tmp_path, monkeypatch):
    fixture_setup(tmp_path, monkeypatch)
    registry, audit = setup_gate(tmp_path)
    params = {"enabled": True, "model_dir": str(tmp_path), "image_id": IMAGE,
              "license_approval": audit.owner_key()}
    local = {"neural_3d": {"providers": {"step1x-3d": params}}}
    cfg = Config.model_validate({"roles": {}, **local})
    cfg.neural_3d.read_local_enablement({"neural_3d": {"providers": {"step1x-3d": {"enabled": True}}}})
    assert registry.status(cfg)["detail"].startswith("Нужно решение по лицензии:")
    cfg.neural_3d.read_local_enablement(local)
    monkeypatch.setattr(neural_3d, "image_available", lambda *_: False)
    assert registry.status(cfg)["detail"].startswith("Не настроено:")
    monkeypatch.setattr(neural_3d, "image_available", lambda image, gate: image == IMAGE and gate.code_revision == REVISION)
    assert registry.status(cfg)["detail"] == "Готово: Step1X-3D (геометрия)."


@pytest.mark.parametrize(("verdict", "dependency_license"), [("red", "MIT"), ("yellow", "unknown"), ("green", "GPL-3.0-only")])
def test_owner_cannot_approve_red_or_unlicensed_dependencies(tmp_path, monkeypatch, verdict, dependency_license):
    fixture_setup(tmp_path, monkeypatch)
    registry, audit = setup_gate(tmp_path, verdict, dependency_license)
    local = {"neural_3d": {"providers": {"step1x-3d": {
        "enabled": True, "model_dir": str(tmp_path), "image_id": IMAGE, "license_approval": audit.owner_key(),
    }}}}
    cfg = Config.model_validate({"roles": {}, **local})
    cfg.neural_3d.read_local_enablement(local)
    status = registry.status(cfg)
    assert status["status"] == "license_required"
    assert "commercial_license" in registry.readiness("step1x-3d", cfg)[0]
    request = NeuralRequest(provider="step1x-3d", reference="ref.png")
    with pytest.raises(ToolError, match="Нужно решение по лицензии"):
        registry.run(request, tmp_path, cfg, None)


def test_worker_contract_uses_venv_and_reads_progress(tmp_path, monkeypatch):
    tree = fixture_setup(tmp_path, monkeypatch)
    task = Workspace(tmp_path / "work")
    cfg = Config(roles={})
    events = []
    runtime = NeuralDocker(task, IMAGE, cfg.sandbox, RunControl(30), model_dir=tree, progress=events.append)

    class FakeProcess:
        returncode = 0

        def __init__(self, argv, **_kwargs):
            assert argv[:2] == ["docker", "run"] and "--pull=never" in argv
            assert argv[argv.index("--network") + 1] == "none"
            assert argv[argv.index("--gpus") + 1] == "device=0"
            assert f"{tree}:/models:ro" in argv
            assert argv[-4:] == [IMAGE, "/opt/venv-step1x/bin/python", "-I", "/work/step1x_worker.py"]
            assert (task.root / "step1x_worker.py").is_file()
            assert json.loads((task.root / "request.json").read_text(encoding="utf-8"))["seed"] == 11
            (task.root / "progress.json").write_text('{"percent":25}', encoding="utf-8")

        def communicate(self, timeout=None):
            if not (task.root / "response.json").is_file():
                (task.root / "response.json").write_text('{"version":1,"mesh":"step1x.glb"}', encoding="utf-8")
                raise subprocess.TimeoutExpired("docker", timeout)
            return "", ""

        def poll(self):
            return self.returncode

    monkeypatch.setattr("agentos.studios.scene.neural_runtime.subprocess.Popen", FakeProcess)
    req = NeuralRequest(provider="step1x-3d", reference="reference.png", seed=11)
    assert Step1X3DProvider().run(req, runtime=runtime).mesh == "step1x.glb"
    assert events == [25]
    (tree / "model_index.json").write_bytes(b"[]")
    with pytest.raises(ToolError, match="не совпал"):
        Step1X3DProvider().run(req, runtime=runtime)


@pytest.mark.parametrize("extra", [".env", "unexpected", "link"])
def test_geometry_mount_rejects_files_outside_the_pinned_snapshot(tmp_path, monkeypatch, extra):
    tree = fixture_setup(tmp_path, monkeypatch)
    assert Step1X3DProvider().check_available(tmp_path)
    if extra == "link":
        (tree / extra).symlink_to(tmp_path / "missing")
    else:
        (tree / extra).write_text("unexpected", encoding="utf-8")
    assert not Step1X3DProvider().check_available(tmp_path)
    with pytest.raises(ToolError, match="набора файлов"):
        step1x_gate.verify_weights(tree, RunControl(5))


def test_worker_reports_reference_without_an_alpha_mask():
    result = b'{"version":1,"error":"reference_alpha_required"}'
    with pytest.raises(ToolError, match="альфа-маской"):
        Step1X3DProvider().read_result(result)


def test_image_is_fixed_to_local_revision(monkeypatch, tmp_path):
    _, audit = setup_gate(tmp_path)

    def inspect(args, **_kwargs):
        assert args[:4] == ["docker", "image", "inspect", "--format"] and args[-1] == IMAGE
        return subprocess.CompletedProcess(args, 0, f"{IMAGE} {REVISION} {audit.owner_key()} null\n", "")

    monkeypatch.setattr(step1x_gate.subprocess, "run", inspect)
    assert step1x_gate.image_available(IMAGE, audit)
    assert not step1x_gate.image_available(IMAGE, audit.model_copy(update={"code_revision": "0" * 40}))


@pytest.mark.live
def test_step1x_live_from_owner_reference(tmp_path):
    selected = os.environ.get("AGENTOS_STEP1X_LIVE_REF")
    if not selected:
        pytest.skip("Укажите AGENTOS_STEP1X_LIVE_REF для проверенного локального референса.")
    cfg = load_config()
    reasons, _ = neural_3d.NEURAL_PROVIDERS.readiness("step1x-3d", cfg)
    if reasons:
        pytest.skip("Доступ заблокирован: " + ", ".join(reasons))
    source = Path(selected)
    assert source.is_file() and source.suffix.lower() in {".png", ".jpg", ".jpeg"}
    filename = "input" + source.suffix.lower()
    (tmp_path / filename).write_bytes(source.read_bytes())
    request = NeuralRequest(provider="step1x-3d", reference=filename,
                            mime="image/png" if source.suffix.lower() == ".png" else "image/jpeg")
    gpu = GpuCoordinator(Path(os.environ.get("AGENTOS_DATA", "~/.local/share/agentos")).expanduser())
    report = neural_3d.NEURAL_PROVIDERS.run(request, tmp_path, cfg, gpu)
    assert report["quality"]["status"] == "not_assessed"
    assert (tmp_path / request.request_id / "finished.glb").is_file()


def test_gate_document_is_found_both_in_checkout_and_in_installed_package(monkeypatch, tmp_path):
    """Вне репозитория `docs/` не упаковано: путь должен уходить на data-файл.

    Защита от регрессии P4/Д3: раньше путь считался один раз при импорте как
    `repo_file("docs", ...)`, то есть в установленном пакете указывал в
    несуществующий `<sys.prefix>/docs/`, и ворота всегда закрывались.
    """
    checkout = step1x_gate.gate_path()
    assert checkout.is_file() and checkout.name == step1x_gate.GATE_NAME
    assert step1x_gate.load_audit() is not None, "в чекауте аудит должен читаться"

    monkeypatch.setattr(step1x_gate, "repo_file", lambda *parts: tmp_path.joinpath(*parts))
    installed = step1x_gate.gate_path()
    assert installed.parent.as_posix().endswith("share/agentos")
    assert installed.name == step1x_gate.GATE_NAME


def test_gate_stays_closed_when_document_is_unreadable(tmp_path):
    """Деградация только в закрытую сторону: нет файла или мусор внутри — аудита нет."""
    assert step1x_gate.load_audit(tmp_path / "нет-такого.md") is None
    broken = tmp_path / "broken.md"
    broken.write_text("```yaml\nstep1x_geometry: [не словарь]\n```\n", encoding="utf-8")
    assert step1x_gate.load_audit(broken) is None


def test_gate_document_is_declared_as_data_file():
    """Пакуется как data-файл: иначе в установленном пакете его снова не будет."""
    pyproject = (Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    assert '"share/agentos" = ["docs/NEURAL_LICENSE_GATE.md"]' in pyproject
