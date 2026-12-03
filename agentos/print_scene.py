"""Хостовая обёртка анализатора STL и подготовки файлов печати."""

import json
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory

from .tools.base import ToolError
from .tools.sandbox import DockerExecutor
from .tools.workspace import Workspace

SOURCE = Path(__file__).parent


def inspect_print(work, mesh, sandbox, settings, *, export="model.3mf", report_name="print-report.json"):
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
            json.dump(settings.model_dump(), stream)
        executor = DockerExecutor(scratch, "agentos-sandbox:3d", sandbox.memory, sandbox.cpus, False)
        command = "python /work/print_mesh.py /work/input.stl /work/settings.json"
        if export is not None:
            command += " /work/model.3mf"
        result = executor.run(command, 240)
        if result.exit_code:
            raise ToolError("Анализ печати не завершён: " + result.format(240)[-1200:])
        report = json.loads(result.stdout.strip().splitlines()[-1])
        if report["3mf"]:
            with scratch.open_file("model.3mf", "rb") as origin, ws.open_file(export, "xb") as output:
                copyfileobj(origin, output)
            report["3mf"] = export
    with ws.open_file(report_name, "w") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    return report
