"""Проверка фиксированного релиза весов, аудита и локального образа Step1X."""

from __future__ import annotations

import hashlib
import re
import subprocess
import sysconfig
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from ...resources import repo_file
from ...tools.base import ToolError
from ...tools.workspace import Workspace
from .licenses import violation

WEIGHTS_REVISION = "bf7084495b3a72222f36549b7942948aa4d9daa7"
WEIGHTS_COMPONENT = "Step1X-3D Geometry 1300m weights"
CODE_COMPONENT = "Step1X-3D code"
GEOMETRY_DIR = "Step1X-3D-Geometry-1300m"
GATE_NAME = "NEURAL_LICENSE_GATE.md"
WEIGHT_FILES = {
    "model_index.json": (670, "d5ab48389b3079791b79b28989c6681d5a4ed085"),
    "scheduler/scheduler_config.json": (414, "c050b0603691e1e6151ea3c445317b2f05fa0ef4"),
    "transformer/config.json": (457, "e41bf70c855285dea9e8b4751781e37d18bbf979"),
    "transformer/diffusion_pytorch_model.safetensors": (
        5265243816, "a8cfc27716009acc60035f2489a9b61de81790625b70aa27a682efc99a5137a9",
    ),
    "vae/config.json": (770, "feb85fac0a393217ecbabdebf9db8683d3ef2138"),
    "vae/diffusion_pytorch_model.safetensors": (
        766401652, "aa1b17360f6614a54ab3b971c966cfe64ff87a5445186b02c666e634b59c8302",
    ),
    "visual_eature_extractor/preprocessor_config.json": (465, "051e8682efc08fe54a2f3ddf6bea75eaab55b04c"),
    "visual_encoder/config.json": (411, "daf3fc91afc738206efa0ef001fd1fee4a49638f"),
    "visual_encoder/diffusion_pytorch_model.safetensors": (
        1217544216, "c07f8abe3af5db214e3341c9f23fb2351cb15591afdae0da8e835dfabc42e850",
    ),
}


class GateComponent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    use: Literal["model", "bundled", "dynamic", "external"]


class GeometryAudit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verdict: Literal["red", "yellow", "green"]
    weights_revision: str = Field(pattern=r"^[a-f0-9]{40}$")
    code_revision: str | None = Field(pattern=r"^[a-f0-9]{40}$")
    components: list[GateComponent] = Field(min_length=1)

    def owner_key(self):
        # Изменение вердикта, ревизий или списка меняет ключ согласования.
        return "geometry:" + hashlib.sha256(self.model_dump_json().encode()).hexdigest()

    def license_problem(self, entries, approval):
        if self.verdict == "red":
            return "этап геометрии заблокирован коммерческим профилем"
        if self.weights_revision != WEIGHTS_REVISION or self.code_revision is None:
            return "требуется аудит точных ревизий весов и кода"
        required = {(value.name, value.version, value.use) for value in self.components}
        if ((WEIGHTS_COMPONENT, self.weights_revision, "model") not in required
                or (CODE_COMPONENT, self.code_revision, "bundled") not in required):
            return "в аудите отсутствует запись весов или кода"
        allowed = {(item.component, item.version, item.use) for item in entries
                   if not violation(item, "commercial")}
        blocked = sorted({name for name, version, use in required - allowed})
        if blocked:
            return "требуется подтверждение компонентов: " + ", ".join(blocked)
        if self.verdict == "yellow" and approval != self.owner_key():
            return "нужно согласование владельца для текущего аудита"
        return None


def gate_path() -> Path:
    """Документ аудита геометрии: в чекауте — `docs/`, в установленном пакете — data-файл.

    Тот же случай, что и у `licenses.registry_path()`: вне репозитория
    `repo_file()` даёт `<sys.prefix>/docs/...`, куда `docs/` не упаковывается.
    Путь считается при каждом обращении, а не один раз при импорте: иначе
    константа навсегда запоминает состояние, в котором модуль загрузили.
    """
    checkout = repo_file("docs", GATE_NAME)
    return checkout if checkout.is_file() else Path(sysconfig.get_path("data")) / "share/agentos" / GATE_NAME


def load_audit(path=None):
    """Аудит из документа ворот. Файла нет или он испорчен — None, ворота закрыты."""
    path = Path(path) if path is not None else gate_path()
    try:
        pattern = r"^```yaml\n(.*?)^```[ \t]*$"
        blocks = re.findall(pattern, path.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL)
        if len(blocks) != 1:
            return None
        return GeometryAudit.model_validate(yaml.safe_load(blocks[0])["step1x_geometry"])
    except (OSError, ValueError, yaml.YAMLError, KeyError, TypeError):
        return None


def geometry_files(directory):
    if directory.is_symlink() or not directory.is_dir():
        return False
    try:
        ws = Workspace(directory, create=False)
        known_dirs = {parent.as_posix() for name in WEIGHT_FILES for parent in Path(name).parents}
        for path in ws.root.rglob("*"):
            relative = path.relative_to(ws.root).as_posix()
            if path.is_symlink() or (relative not in WEIGHT_FILES and relative not in known_dirs):
                return False
            if relative in known_dirs and not path.is_dir():
                return False
        for name, (size, _) in WEIGHT_FILES.items():
            path = ws.resolve(name)
            if not path.is_file() or path.stat().st_size != size:
                return False
    except (OSError, ToolError):
        return False
    return True


def verify_weights(directory, control):
    if not geometry_files(directory):
        raise ToolError("Папка геометрии Step1X отличается от проверенного набора файлов.")
    ws = Workspace(directory, create=False)
    for name, (size, expected) in WEIGHT_FILES.items():
        digest = hashlib.sha256() if len(expected) == 64 else hashlib.sha1(usedforsecurity=False)
        if len(expected) == 40:
            digest.update(f"blob {size}\0".encode())
        with ws.open_file(name, "rb") as stream:
            for data in iter(lambda: stream.read(8 * 1024 * 1024), b""):
                control.check()
                digest.update(data)
        if digest.hexdigest() != expected:
            raise ToolError(f"Файл весов Step1X не совпал с проверенной ревизией: {name}.")


def image_available(image_id, audit):
    if not image_id:
        return False
    try:
        result = subprocess.run([
            "docker", "image", "inspect", "--format",
            ('{{.Id}} {{index .Config.Labels "org.opencontainers.image.revision"}} '
            '{{index .Config.Labels "io.agentos.step1x.audit"}} {{json .Config.Entrypoint}}'), image_id,
        ], capture_output=True, text=True, timeout=4, check=False)
        identity = f"{image_id} {audit.code_revision} {audit.owner_key()}"
        return result.returncode == 0 and result.stdout.strip() in {identity + " null", identity + " []"}
    except (OSError, subprocess.TimeoutExpired):
        return False
