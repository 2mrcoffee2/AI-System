"""Подготовка печатной фигурки из локального GLB конструктора."""

import json
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory

from pydantic import BaseModel, Field, model_validator

from .print_scene import inspect_print
from .scene_tools import ASSET_IMAGE
from .tools.base import ToolError
from .tools.sandbox import DockerExecutor
from .tools.workspace import Workspace

SOURCE = Path(__file__).parent
FIGURINE_FILES = ("figurine.stl", "figurine.3mf", "figurine-report.json")


class FigurineSettings(BaseModel):
    height_mm: float = Field(default=80, ge=25, le=220)
    base_mm: float = Field(default=3, ge=1.6, le=12)
    hollow_wall_mm: float | None = Field(default=None, ge=0.8, le=5)

    @model_validator(mode="after")
    def check_base(self):
        if (
            self.hollow_wall_mm is not None
            and self.base_mm <= self.hollow_wall_mm + 0.4
        ):
            raise ValueError(
                "Подставка должна быть толще стенки полости минимум на 0,4 мм."
            )
        return self


def prepare_figurine(work, glb, sandbox, printer, settings):
    ws = Workspace(work)
    source = ws.resolve(glb)
    if (
        source.suffix.lower() != ".glb"
        or not source.is_file()
        or source.stat().st_size > 32_000_000
    ):
        raise ToolError("Подайте локальный GLB размером до 32 МБ.")
    if any(ws.resolve(name, writable=True).exists() for name in FIGURINE_FILES):
        raise ToolError("Файлы фигурки уже есть. Используйте отдельную рабочую папку.")
    with TemporaryDirectory(dir=ws.root, prefix=".agentos-figurine-") as directory:
        scratch = Workspace(directory)
        with (
            ws.open_file(glb, "rb") as stream,
            scratch.open_file("input.glb", "wb") as staged,
        ):
            if stream.read(4) != b"glTF":
                raise ToolError("Файл не является бинарным GLB.")
            stream.seek(0)
            copyfileobj(stream, staged)
        for name in ("blender_figurine.py", "hollow_figurine.py"):
            with scratch.open_file(name, "w") as stream:
                stream.write((SOURCE / name).read_text(encoding="utf-8"))
        with scratch.open_file("figurine-settings.json", "w") as stream:
            json.dump(settings.model_dump(), stream)
        executor = DockerExecutor(
            scratch, ASSET_IMAGE, sandbox.memory, sandbox.cpus, False
        )
        solid = executor.run(
            "blender --background --factory-startup --threads 2 --python-exit-code 1 "
            "--python /work/blender_figurine.py",
            180,
        )
        if solid.exit_code:
            raise ToolError(
                "Blender не подготовил фигурку: " + solid.format(180)[-1600:]
            )
        mesh, hollow = "solid.stl", None
        if settings.hollow_wall_mm is not None:
            result = executor.run("python /work/hollow_figurine.py", 180)
            if result.exit_code:
                raise ToolError(
                    "Полость не прошла геометрическую проверку: "
                    + result.format(180)[-1600:]
                )
            mesh = "hollow.stl"
            with scratch.open_file("hollow-metrics.json") as stream:
                hollow = json.load(stream)
        report = inspect_print(scratch, mesh, sandbox, printer, export="figurine.3mf")
        if (
            report["shells"] != 1
            or not report["watertight"]
            or report["normals"] != "outward"
            or not report["3mf"]
        ):
            raise ToolError(
                "Фигурка должна быть единым замкнутым телом с наружными нормалями."
            )
        height = report["extents"][2]
        if abs(height - settings.height_mm) > max(0.25, settings.height_mm * 0.01):
            raise ToolError("Высота после подготовки выходит за заданный допуск.")
        if not report["print"]["input_orientation"]["flat_base"]:
            raise ToolError("Проверка не подтвердила плоский срез основания.")
        with scratch.open_file("solid-metrics.json") as stream:
            solid_metrics = json.load(stream)
        report["figurine"] = {
            "settings": settings.model_dump(),
            "solid_preparation": solid_metrics,
            "hollow": hollow,
            "files": list(FIGURINE_FILES),
        }
        for source_name, target_name in (
            (mesh, "figurine.stl"),
            ("figurine.3mf", "figurine.3mf"),
        ):
            with (
                scratch.open_file(source_name, "rb") as stream,
                ws.open_file(target_name, "xb") as target,
            ):
                copyfileobj(stream, target)
        with ws.open_file("figurine-report.json", "xb") as output:
            output.write(json.dumps(report, indent=2, ensure_ascii=False).encode())
    return report
