"""Хост-обёртка доводки сетки персонажа (H.4): запускает agentos/character_finish.py
в agentos-sandbox:3d-assets через существующий DockerExecutor. Хост не импортирует bpy."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

from pydantic import BaseModel, Field

from .tools.base import ToolError
from .tools.sandbox import DockerExecutor
from .tools.workspace import Workspace

FINISH_SCRIPT = Path(__file__).with_name("character_finish.py").read_text(encoding="utf-8")
ASSET_IMAGE = "agentos-sandbox:3d-assets"
FINISH_FILES = ("finished.glb", "finished.blend", "finish-report.json")


class FinishSpec(BaseModel):
    """H.4: входная сетка и необязательные целевые параметры доводки."""

    input: str = Field(description="Относительный путь к GLB/OBJ/PLY в рабочей папке")
    target_triangles: int | None = Field(default=None, ge=1)
    height_m: float | None = Field(default=None, gt=0, le=12)
    rig: bool = False
    project_color: bool = False


class CharacterFinishTools:
    def __init__(self, ws: Workspace, executor: DockerExecutor):
        if executor.allow_network or executor.image != ASSET_IMAGE:
            raise ToolError("Доводка сетки требует образ agentos-sandbox:3d-assets без сети")
        self.ws = ws
        self.executor = executor

    def finish(self, spec: FinishSpec, *, timeout_s: int = 180) -> dict:
        source = self.ws.resolve(spec.input)
        if source.suffix.lower() not in (".glb", ".gltf", ".obj", ".ply") or not source.is_file():
            raise ToolError("Для доводки нужна сетка GLB/GLTF/OBJ/PLY в рабочей папке")
        with self.ws.open_file("character_finish.py", "w") as stream:
            stream.write(FINISH_SCRIPT)
        if spec.project_color:
            if not self.ws.resolve("reference.png").is_file():
                raise ToolError("Для проекции нужен reference.png.")
            with self.ws.open_file("blender_project_color.py", "w") as stream:
                stream.write(Path(__file__).with_name("blender_project_color.py").read_text(encoding="utf-8"))
        with self.ws.open_file("finish-spec.json", "w") as stream:
            stream.write(spec.model_dump_json())
        command = shlex.join(["blender", "--background", "--factory-startup", "--threads", "2",
                              "--python-exit-code", "1", "--python", "/work/character_finish.py"])
        result = self.executor.run(command, timeout_s)
        if result.timed_out:
            raise ToolError(f"Доводка не закончилась за {timeout_s} с.")
        report_path = self.ws.resolve("finish-report.json")
        if result.exit_code or not report_path.is_file():
            raise ToolError("Доводка сетки не подтвердила результат: " + result.format(timeout_s)[-1500:])
        for name in ("finished.glb", "finished.blend"):
            if not self.ws.resolve(name).is_file():
                raise ToolError(f"Доводка не создала {name}")
        return json.loads(report_path.read_text(encoding="utf-8"))


def finish_quality_summary(report: dict) -> str:
    """Короткая человекочитаемая оценка отчёта доводки (до/после, качество риггинга)."""
    before, after = report["before"], report["after"]
    parts = [f"Треугольники: {before['triangles']} → {after['triangles']}",
             (f"Оболочки: {before['shells']} → {after['shells']} "
              f"(удалено мелких: {report['removed_small_shells']})"),
             (f"Замкнутость: {'да' if before['watertight'] else 'нет'} → "
              f"{'да' if after['watertight'] else 'нет'}")]
    rig = report.get("rig_quality")
    if rig:
        parts.append(f"Риггинг: {rig['status']}" + (f" ({'; '.join(rig['reasons'])})"
                     if rig["reasons"] else ""))
    return "; ".join(parts)
