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
        build = "blender --background --factory-startup --threads 2 --python-exit-code 1 --python /work/blender_figurine.py"
        solid = executor.run(build, 180)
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
        for name in ("blender_print_budget.py", "figurine_orientation.py", "mesh_report.py", "print_mesh.py"):
            with scratch.open_file(name, "w") as stream:
                stream.write((SOURCE / name).read_text(encoding="utf-8"))
        source_report = inspect_print(scratch, mesh, sandbox, printer, export=None, repair=True)
        repair = source_report["print"]["repair"]
        prepared = source_report.get("repaired_mesh", mesh)
        if prepared != mesh and hollow and (
            source_report["volume_mm3"] >= hollow["solid_volume_mm3"] * .99
            or abs(source_report["extents"][2] - settings.height_mm) > settings.height_mm * .01
        ):
            repair = {"status": "rejected", "reason": "Изменились высота или объём полости."}
            prepared = mesh
            source_report = inspect_print(scratch, mesh, sandbox, printer, export=None)
        budget = {"initial_faces": source_report["faces"], "accepted": False}
        mesh = prepared
        if source_report["faces"] > 60000:
            with scratch.open_file(prepared, "rb") as origin, scratch.open_file("prepared.stl", "wb") as target:
                copyfileobj(origin, target)
            reduced = executor.run("blender -b --factory-startup -t 2 --python-exit-code 1 -P /work/blender_print_budget.py", 180)
            if not reduced.exit_code:
                trial = inspect_print(scratch, "budget.stl", sandbox, printer, export=None)
                old, new = source_report["wall"], trial["wall"]
                if (trial["faces"] <= 60000 and trial["watertight"] and trial["shells"] == 1
                    and trial["normals"] == "outward" and trial["genus"] == source_report["genus"]
                    and trial["print"]["input_orientation"]["flat_base"] and old and new
                    and new["p05_mm"] >= old["p05_mm"] - .02
                    and new["thin_area_percent"] <= old["thin_area_percent"] + .2):
                    mesh = "budget.stl"
                    budget["accepted"] = True
                budget.update(candidate_faces=trial["faces"], candidate_wall=new, previous_wall=old)
        with scratch.open_file("orientation-settings.json", "w") as stream:
            json.dump(printer.analysis_settings() | {"mesh": mesh, "base_mm": settings.base_mm}, stream)
        orient = executor.run("python /work/figurine_orientation.py", 240)
        if orient.exit_code:
            raise ToolError("Ошибка выбора ориентации: " + orient.format(180)[-1000:])
        mesh = "oriented.stl"
        with scratch.open_file("orientation.json") as stream:
            orientation = json.load(stream)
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
        if hollow:
            hollow["export_volume_mm3"] = report["volume_mm3"]
        checks = report["print"]["checks"]
        reasons = [text for key, text in (("wall", "Остались тонкие стенки."),
                   ("detail", "Детали меньше допуска профиля."), ("volume", "Превышен объём принтера."))
                   if checks[key] is not True]
        if report["faces"] > 60000:
            reasons.append("Упрощение до 60 000 граней не прошло контроль геометрии и толщины.")
        supports = orientation["selected"]["overhang_fraction"] > .02
        verdict = "не готово" if reasons else "готово с поддержками" if supports else "готово"
        if supports:
            reasons.append("Свесы превышают допустимый угол на более чем 2% поверхности.")
        report["figurine"] = {
            "readiness": verdict, "reasons": reasons or ["Проверки профиля пройдены."],
            "orientation": orientation, "budget": budget, "repair": repair,
            "settings": settings.model_dump(),
            "solid_preparation": solid_metrics,
            "hollow": hollow,
            "files": list(FIGURINE_FILES),
        }
        report["print"].update(readiness=verdict, reasons=report["figurine"]["reasons"], repair=repair)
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
