"""Исполняемый маршрут оценки печатных шаблонов."""

import json
from pathlib import Path
from shutil import copyfileobj

from .config import PrintCfg
from .print_scene import inspect_print
from .scene_asset import report_with_quality
from .scene_templates import VERSIONS, render_organizer, template_record
from .scene_tools import ASSET_IMAGE
from .tools.base import ToolError
from .tools.sandbox import DockerExecutor
from .tools.workspace import Workspace

SOURCE = Path(__file__).parent


def render_print_request(request, work, sandbox, stage, printer=None):
    if request.template_id not in VERSIONS:
        raise ValueError("Для печатного запроса нужен известный template_id.")
    schema = VERSIONS[request.template_id][0]
    spec = schema.model_validate(request.template_parameters)
    record = template_record(spec, template_id=request.template_id)
    built = render_organizer(record, work, sandbox, stage)
    ws = Workspace(work)
    with ws.open_file(built.mesh, "rb") as origin, ws.open_file("print-preview.stl", "wb") as copy:
        copyfileobj(origin, copy)
    export = ws.resolve("model.3mf", writable=True)
    # Каждый повтор оценки перезаписывает только свой производный файл.
    export.unlink(missing_ok=True)
    measured = inspect_print(ws, "print-preview.stl", sandbox, printer or PrintCfg())
    for name in ("blender_asset.py", "blender_print_preview.py"):
        with ws.open_file(name, "w") as stream:
            stream.write((SOURCE / name).read_text(encoding="utf-8"))
    executor = DockerExecutor(ws, ASSET_IMAGE, sandbox.memory, sandbox.cpus, False)
    result = executor.run("blender --background --factory-startup --threads 2 --python-exit-code 1 "
                          "--python /work/blender_print_preview.py", 90)
    if result.exit_code:
        raise ToolError("Превью печатной детали не получено: " + result.format(90)[-1200:])
    geometry = {"watertight": measured["watertight"], "outward_normals": measured["normals"] == "outward",
                "3mf": bool(measured["3mf"])}
    report = report_with_quality(measured | {
        "template": record, "triangles": measured["faces"], "dimensions_m": [x/1000 for x in measured["extents"]],
        "validity": {"status": "passed" if all(geometry.values()) else "failed", "checks": geometry},
    })
    with ws.open_file("scene-report.json", "w") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    return ws, report
