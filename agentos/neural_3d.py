"""Контракт и закрытый по умолчанию реестр локальных адаптеров Image → 3D."""

from __future__ import annotations

import json
import shutil
from abc import ABC, abstractmethod
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .bitmaps import MAX_UPLOAD, decode_bitmap
from .character_finish_tools import FINISH_FILES, CharacterFinishTools, FinishSpec
from .fidelity import fidelity
from .gpu import GpuBusy
from .licenses import load_registry, violation
from .neural_config import ProviderId
from .neural_rank import neural_score
from .neural_runtime import NeuralDocker, RunControl
from .scene_asset import report_with_quality
from .scene_tools import ASSET_IMAGE
from .step1x_gate import (
    GATE_PATH,
    GEOMETRY_DIR,
    WEIGHTS_COMPONENT,
    WEIGHTS_REVISION,
    geometry_files,
    image_available,
    load_audit,
    verify_weights,
)
from .tools.base import ToolError
from .tools.workspace import Workspace

NEURAL_PENDING = "Не настроено: модель не установлена; требуется проверка лицензии"
CANDIDATES = ("trellis-2", "triposr", "instantmesh", "unique3d", "hi3dgen", "spar3d",
              "hunyuan3d", "sam-3d", "hi3d")
CUSTOM_LICENSES = {"hunyuan3d", "sam-3d", "hi3d"}


class NeuralRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(default=1, ge=1, le=1)
    provider: ProviderId
    request_id: str = Field(default_factory=lambda: uuid4().hex, pattern=r"^[a-f0-9]{32}$")
    reference: str = Field(min_length=1, max_length=120)
    mime: Literal["image/png", "image/jpeg"] = "image/png"
    seed: int = Field(default=0, ge=0, le=2**32-1)
    target_triangles: int = Field(default=10_000, ge=100, le=200_000)
    height_m: float | None = Field(default=None, gt=0, le=12)
    rig: StrictBool = False


class ProviderResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(default=1, ge=1, le=1)
    mesh: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}\.glb$")


class Image3DProvider(ABC):
    """Доверенный адаптер. Параметры API передаются JSON в Docker."""

    provider_id: str
    license_component: str
    license_version: str
    model_files: tuple[str, ...]
    required_components: tuple[tuple[str, str, str], ...] = ()

    def check_available(self, model_dir: Path) -> bool:
        if not self.model_files or not model_dir.is_dir():
            return False
        ws = Workspace(model_dir)
        try:
            return all(ws.resolve(name).is_file() and ws.resolve(name).stat().st_size > 0
                       for name in self.model_files)
        except (OSError, ValueError, ToolError):
            return False

    def runtime_parameters(self, entry, directory):
        return getattr(self, "image", ASSET_IMAGE), directory

    @abstractmethod
    def run(self, request: NeuralRequest, *, runtime: NeuralDocker) -> ProviderResult:
        """Собрать самодостаточный GLB и вернуть локальное имя результата."""


class ContainerImage3DProvider(Image3DProvider, ABC):
    """Адаптер существующего образа с фиксированными параметрами запуска."""

    image: str
    command: tuple[str, ...]

    def run(self, request, *, runtime):
        with runtime.ws.open_file("request.json", "w") as stream:
            stream.write(request.model_dump_json())
        execution = runtime.execute(1800, executable=list(self.command))
        if execution.timed_out:
            raise TimeoutError("Истёк таймаут провайдера.")
        if execution.exit_code:
            raise ToolError(f"Провайдер завершился с кодом {execution.exit_code}.")
        with runtime.ws.open_file("response.json", "rb") as stream:
            return self.read_result(stream.read(16_384))

    def read_result(self, payload):
        return ProviderResult.model_validate_json(payload)


class Step1X3DProvider(ContainerImage3DProvider):
    """Геометрия Step1X из аудированного образа с отдельным venv."""

    provider_id = "step1x-3d"
    license_component = WEIGHTS_COMPONENT
    license_version = WEIGHTS_REVISION
    command = ("/opt/venv-step1x/bin/python", "-I", "/work/step1x_worker.py")

    def check_available(self, model_dir):
        return (not model_dir.is_symlink() and
                geometry_files(model_dir / GEOMETRY_DIR))

    def runtime_parameters(self, entry, directory):
        return entry.image_id, directory / GEOMETRY_DIR

    def run(self, request, *, runtime):
        if runtime.allow_network or runtime.model_dir is None or not runtime.gpu:
            raise ToolError("Для Step1X требуется локальный GPU-контейнер без сети и с весами.")
        verify_weights(runtime.model_dir, runtime.control)
        script = Path(__file__).with_name("step1x_worker.py")
        with runtime.ws.open_file(script.name, "w") as stream:
            stream.write(script.read_text(encoding="utf-8"))
        return super().run(request, runtime=runtime)

    def read_result(self, payload):
        data = json.loads(payload)
        if data == {"version": 1, "error": "reference_alpha_required"}:
            raise ToolError("Для Step1X нужен PNG с отдельной альфа-маской объекта.")
        return ProviderResult.model_validate(data)


class NeuralRegistry:
    def __init__(self, providers=(), *, license_path=None, step1x_gate_path=GATE_PATH):
        self.adapters = {provider.provider_id: provider for provider in providers}
        self.license_path = license_path
        self.step1x_gate_path = step1x_gate_path

    def readiness(self, name, config):
        reasons, directory, _detail = self.provider_state(name, config)
        return reasons, directory

    def license_entries(self):
        try:
            return load_registry(self.license_path)
        except (OSError, ValueError):
            return []

    def provider_state(self, name, config):
        provider = self.adapters.get(name)
        entry = config.neural_3d.providers.get(name)
        directory = Path(entry.model_dir).expanduser() if entry and entry.model_dir else None
        if directory is not None and not directory.is_absolute():
            directory = config.root / directory
        reasons = []
        if not config.neural_3d.enabled_by_owner(name):
            reasons.append("config_local")
        if not provider:
            reasons.append("adapter")
        if not provider or directory is None or not provider.check_available(directory):
            reasons.append("model_files")
        if entry and entry.profile == "personal" and not config.neural_3d.personal_by_owner(name):
            reasons.append("personal_opt_in")
        if isinstance(provider, Step1X3DProvider):
            detail = self.step1x_status(config, entry, reasons)
            return reasons, directory, detail
        if not provider or name in CUSTOM_LICENSES or not self.approved_license(provider, entry.profile if entry else "commercial"):
            reasons.append("commercial_license")
        return reasons, directory, NEURAL_PENDING

    def step1x_status(self, config, entry, reasons):
        audit = load_audit(self.step1x_gate_path)
        approved = config.neural_3d.owner_approval(Step1X3DProvider.provider_id)
        problem = (audit.license_problem(self.license_entries(), approved) if audit
                   else "отсутствует проверяемый аудит геометрии")
        if problem:
            reasons.append("commercial_license")
            return "Нужно решение по лицензии: Step1X-3D — " + problem + "."
        if "config_local" in reasons or "model_files" in reasons:
            missing = []
            if "config_local" in reasons:
                missing.append("включение в config.local.yaml")
            if "model_files" in reasons:
                missing.append("файлы геометрии")
            return "Не настроено: Step1X-3D — " + ", ".join(missing) + "."
        if not image_available(entry.image_id, audit):
            reasons.append("runtime_image")
            return "Не настроено: Step1X-3D — нет локального образа нужной ревизии."
        return "Готово: Step1X-3D (геометрия)."

    def approved_license(self, provider, profile="commercial"):
        required = ((provider.license_component, provider.license_version, "model"), *provider.required_components)
        allowed = {(entry.component, entry.version, entry.use) for entry in self.license_entries()
                   if not violation(entry, profile)}
        return all(component in allowed for component in required)

    def usage(self, name, config):
        entry = config.neural_3d.providers.get(name)
        profile = entry.profile if entry else "commercial"
        provider = self.adapters.get(name)
        reasons = ["Личный профиль: только личное использование"] if profile == "personal" else []
        if provider and not self.approved_license(provider):
            reasons.append("Коммерческий допуск компонента не подтверждён: " + provider.license_component)
        return {"profile": profile, "commercial_ok": not reasons, "license_reasons": reasons}

    def status(self, config):
        names = dict.fromkeys((*CANDIDATES, *self.adapters, *config.neural_3d.providers))
        rows = []
        step1x = None
        for name in names:
            reasons, _directory, detail = self.provider_state(name, config)
            rows.append({"id": name, "available": not reasons, "reasons": reasons, **self.usage(name, config)})
            if name == Step1X3DProvider.provider_id and name in config.neural_3d.providers:
                step1x = (reasons, detail)
        if step1x:
            reasons, detail = step1x
            status = "license_required" if "commercial_license" in reasons else (
                "unconfigured" if reasons else "available")
        else:
            ready = any(row["available"] for row in rows)
            status = "available" if ready else "unconfigured"
            detail = "Настроен локальный адаптер 3D." if ready else NEURAL_PENDING
        return {"status": status, "detail": detail, "providers": rows}

    def run(self, request, workspace, config, gpu, *, cancel=None, progress=None):
        reasons, model_dir, detail = self.provider_state(request.provider, config)
        if reasons:
            raise ToolError(detail + " · " + ", ".join(reasons))
        control = RunControl(config.neural_3d.providers[request.provider].timeout_s, cancel)
        report_stage = progress or (lambda _stage, _percent: None)
        return run_pipeline(self, request, Workspace(workspace), config, gpu, model_dir, control, report_stage)


def run_pipeline(registry, request, ws, config, gpu, model_dir, control, progress):
    control.check()
    usage = registry.usage(request.provider, config)
    destination = ws.resolve(request.request_id, writable=True)
    if destination.exists():
        raise ToolError("Результат этого запроса уже сохранён.")
    with ws.open_file(request.reference, "rb") as stream:
        reference = decode_bitmap(stream.read(MAX_UPLOAD + 1), request.mime, max_bytes=MAX_UPLOAD)
    provider = registry.adapters[request.provider]
    with TemporaryDirectory(dir=ws.root, prefix=".neural-3d-") as directory:
        work = Workspace(directory)
        with work.open_file("reference.png", "wb") as stream:
            stream.write(reference)
        staged = request.model_copy(update={"reference": "reference.png", "mime": "image/png"})
        entry = config.neural_3d.providers[request.provider]
        image, mount = provider.runtime_parameters(entry, model_dir)
        inference_sandbox = (config.sandbox.model_copy(update={"memory": f"{entry.memory_gb}g"})
                             if entry.memory_gb is not None else config.sandbox)
        runtime = NeuralDocker(work, image, inference_sandbox, control,
                               model_dir=mount, progress=lambda value: progress("inference", 10 + value*6//10))
        progress("waiting_gpu", 0)
        try:
            with gpu.image_work(cancel=control):
                control.check()
                reasons, current_dir = registry.readiness(request.provider, config)
                if reasons or current_dir != model_dir or registry.usage(request.provider, config) != usage:
                    raise ToolError("Доступность провайдера изменилась перед запуском.")
                progress("inference", 10)
                output = ProviderResult.model_validate(provider.run(staged, runtime=runtime))
        except GpuBusy:
            control.check()
            raise
        control.check()
        source = work.resolve(output.mesh)
        if not source.is_file() or not 12 <= source.stat().st_size <= 32_000_000:
            raise ToolError("Провайдер не сохранил допустимый GLB.")
        with work.open_file(output.mesh, "rb") as stream:
            if stream.read(4) != b"glTF":
                raise ToolError("Результат провайдера не является GLB.")
        progress("finish", 75)
        cpu = NeuralDocker(work, ASSET_IMAGE, config.sandbox, control)
        finish = CharacterFinishTools(work, cpu).finish(FinishSpec(
            input=output.mesh, target_triangles=request.target_triangles, height_m=request.height_m, rig=request.rig,
            project_color=True))
        progress("fidelity", 90)
        package = Path(__file__).parent
        for name in ("blender_asset.py", "blender_neural_preview.py"):
            with work.open_file(name, "w") as stream:
                stream.write((package / name).read_text(encoding="utf-8"))
        preview = cpu.run("blender --background --threads 2 --factory-startup --python-exit-code 1 "
                          "--python /work/blender_neural_preview.py", 90)
        front = work.resolve("front.png")
        if preview.exit_code or not front.is_file():
            raise ToolError("Фронтальный ракурс для оценки получен с ошибкой.")
        measured = fidelity(front, work.resolve("reference.png"))
        projection = finish.get("color_projection")
        color_coverage = ([{"id": "reference_color", "feature": "Цвет референса",
                            "status": projection["status"], "reason": projection["reason"]}] if projection else [])
        files = [*FINISH_FILES, "front.png", "scene-report.json"]
        result = report_with_quality({"version": 1, "status": "done", "provider": request.provider,
                                      "request_id": request.request_id, "files": files,
                                      "finish": finish, "fidelity": measured, "coverage": color_coverage})
        result["ranking"] = neural_score(result)
        result.update(usage)
        ready = work.resolve("ready", writable=True)
        ready.mkdir()
        for filename in files[:-1]:
            with work.open_file(filename, "rb") as source_stream, (ready / filename).open("xb") as dest:
                shutil.copyfileobj(source_stream, dest)
        files.append("scene-manifest.json")
        (ready / "scene-manifest.json").write_text(json.dumps({**usage, "files": files}, ensure_ascii=False),
                                                  encoding="utf-8")
        (ready / "scene-report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        control.check()
        ready.rename(destination)
    progress("done", 100)
    return result


NEURAL_PROVIDERS = NeuralRegistry([Step1X3DProvider()])
