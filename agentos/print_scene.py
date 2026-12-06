"""Хостовая обёртка анализатора STL и подготовки файлов печати."""

import json
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory

from .tools.base import ToolError
from .tools.sandbox import DockerExecutor
from .tools.workspace import Workspace

SOURCE = Path(__file__).parent


def inspect_print(work, mesh, sandbox, settings, *, export="model.3mf", report_name="print-report.json", repair=False):
    ws = work if isinstance(work, Workspace) else Workspace(work)
    source = ws.resolve(mesh)
    if source.suffix.lower() != ".stl" or not source.is_file():
        raise ToolError("Для печати укажите STL внутри рабочей папки.")
    if export is not None:
        target = ws.resolve(export, writable=True)
        if target.suffix.lower() != ".3mf" or target.exists():
            raise ToolError("Имя экспорта должно быть новым файлом 3MF.")
    with TemporaryDirectory(dir=ws.root, prefix=".agentos-print-") as directory:
        scratch = Workspace(directory)
        with ws.open_file(mesh, "rb") as origin, scratch.open_file("input.stl", "wb") as staged:
            copyfileobj(origin, staged)
        for name in ("mesh_report.py", "print_mesh.py"):
            with scratch.open_file(name, "w") as stream:
                stream.write((SOURCE / name).read_text(encoding="utf-8"))
        with scratch.open_file("settings.json", "w") as stream:
            json.dump(settings.analysis_settings(), stream)
        executor = DockerExecutor(scratch, "agentos-sandbox:3d", sandbox.memory, sandbox.cpus, False)
        command = "python /work/print_mesh.py /work/input.stl /work/settings.json"
        if export is not None:
            command += " /work/model.3mf"
        result = executor.run(command, 240)
        if result.exit_code:
            raise ToolError("Анализ печати не завершён: " + result.format(240)[-1200:])
        report = json.loads(result.stdout.strip().splitlines()[-1])
        if repair:
            report = try_thicken(scratch, executor, sandbox, report, export is not None)
            if report["print"]["repair"]["status"] == "accepted":
                with scratch.open_file("repair.stl", "rb") as origin, ws.open_file("thickened.stl", "xb") as output:
                    copyfileobj(origin, output)
                report["repaired_mesh"] = "thickened.stl"
        if report["3mf"]:
            with scratch.open_file(report["3mf"], "rb") as origin, ws.open_file(export, "xb") as output:
                copyfileobj(origin, output)
            report["3mf"] = export
    with ws.open_file(report_name, "w") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    return report


def try_thicken(scratch, analyzer, sandbox, original, export):
    """Принять отдельную сетку только после повторной проверки."""
    wall = original.get("wall") or {}
    note = {"status": "skipped", "reason": "Нужны тонкие зоны на замкнутой сетке из одной оболочки."}
    original["print"]["repair"] = note
    if not (original["watertight"] and original["normals"] == "outward" and original["shells"] == 1
            and wall.get("thin_status") in {"warn", "not_ready"} and wall.get("thin_points_mm")):
        return original
    for name in ("hollow_figurine.py", "repair_thin_mesh.py"):
        with scratch.open_file(name, "w") as stream:
            stream.write((SOURCE / name).read_text(encoding="utf-8"))
    with scratch.open_file("repair-settings.json", "w") as stream:
        json.dump(wall | {"extents": original["extents"],
                          "protect_base": original["print"]["input_orientation"]["flat_base"]}, stream)
    editor = DockerExecutor(scratch, "agentos-sandbox:3d-assets", sandbox.memory, sandbox.cpus, False)
    output = editor.run("python /work/repair_thin_mesh.py", 180)
    note.update(status="rejected", reason="Утолщение не прошло повторную проверку, оставлен исходник.")
    if output.exit_code:
        detail = output.stderr.strip().splitlines()
        note["reason"] = detail[-1].removeprefix("ValueError: ") if detail else note["reason"]
        if wall["thin_status"] != "ok":
            note["reason"] += " Исходная сетка не готова к печати."
        return original
    command = "python /work/print_mesh.py /work/repair.stl /work/settings.json"
    checked = analyzer.run(command + (" /work/repaired.3mf" if export else ""), 240)
    if checked.exit_code:
        return original
    candidate = json.loads(checked.stdout.strip().splitlines()[-1])
    new = candidate.get("wall") or {}
    previous = wall["thin_area_percent"]
    current = new.get("thin_area_percent", 100)
    note.update(before_percent=previous, after_percent=current, candidate_extents=candidate["extents"])
    if not (candidate["watertight"] and candidate["normals"] == "outward"
            and candidate["shells"] == original["shells"] and current < previous
            and candidate.get("genus") == original.get("genus")
            and new.get("thin_status") != "unavailable"
            and candidate["volume_mm3"] < original["volume_mm3"] * 2.5
            and all(abs(a-b) <= wall["min_wall_mm"]*1.25 for a, b in
                    zip(candidate["extents"], original["extents"], strict=True))
            and (not original["print"]["checks"]["volume"] or candidate["print"]["checks"]["volume"])
            and (not original["print"]["input_orientation"]["flat_base"]
                 or candidate["print"]["input_orientation"]["flat_base"])
            and (not export or candidate["3mf"])):
        return original
    candidate["print"]["repair"] = {"status": "accepted", "before_percent": previous, "after_percent": current}
    return candidate
