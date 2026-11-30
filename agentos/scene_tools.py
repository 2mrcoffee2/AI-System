"""Рендер и проверка 3D-геометрии внутри Docker без сети."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

from pydantic import BaseModel, Field

from .tools.base import Tool, ToolError, ToolRegistry
from .tools.sandbox import DockerExecutor
from .tools.workspace import Workspace

# Текст скрипта анализа (agentos/mesh_report.py) для `python -c` в контейнере 3D.
MESH_REPORT = Path(__file__).with_name("mesh_report.py").read_text(encoding="utf-8")
BLENDER_PREVIEW = Path(__file__).with_name("blender_preview.py").read_text(encoding="utf-8")
ASSET_IMAGE = "agentos-sandbox:3d-assets"


def openscad_command(script: str, output: str, *, preview: bool = False) -> str:
    """Компиляция STL без X11 и кадрирование всей сцены для PNG."""
    parts = (["xvfb-run", "-a", "openscad", "--autocenter", "--viewall", "--projection=o",
              "--camera=0,0,0,70,0,12,0", "--imgsize=800,600"] if preview
             else ["openscad", "--hardwarnings", "--export-format", "binstl"])
    return shlex.join([*parts, "-o", output, script])


class RenderSceneArgs(BaseModel):
    script: str = Field(description="Относительный путь к сценарию в рабочей папке")
    backend: str = Field(pattern="^(blender|openscad|cadquery)$")
    format: str = Field(default="png", pattern="^(png|stl|glb)$")


class InspectMeshArgs(BaseModel):
    path: str = Field(description="Относительный путь к STL в рабочей папке")


class SceneTools:
    def __init__(self, ws: Workspace, executor: DockerExecutor):
        if executor.allow_network or executor.image not in {"agentos-sandbox:3d", ASSET_IMAGE}:
            raise ToolError("3D-инструменты требуют образ agentos-sandbox:3d без сети")
        self.ws = ws
        self.executor = executor

    def render(self, args: RenderSceneArgs) -> str:
        source = self.ws.resolve(args.script)
        if not source.is_file():
            raise ToolError("Сценарий сцены не найден")
        expected = ".scad" if args.backend == "openscad" else ".py"
        if source.suffix.lower() != expected:
            raise ToolError(f"Для {args.backend} нужен файл {expected}")
        if args.backend == "cadquery" and args.format == "png":
            raise ToolError("CadQuery экспортирует STL или GLB; для PNG используйте Blender")
        if args.backend == "openscad" and args.format == "glb":
            raise ToolError("OpenSCAD не экспортирует GLB; используйте Blender")
        destination = self.ws.resolve(f"_renders/{source.stem}.{args.format}", writable=True)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.unlink(missing_ok=True)
        script = "/work/" + source.relative_to(self.ws.root).as_posix()
        output = "/work/" + destination.relative_to(self.ws.root).as_posix()
        if args.backend == "blender":
            parts = ["blender", "--background", "--threads", "2", "--python-exit-code", "1", "--python",
                     "/opt/agentos/render_blender.py", "--", script, output]
            command = shlex.join(parts)
        elif args.backend == "openscad":
            command = openscad_command(script, output, preview=args.format == "png")
        else:
            command = shlex.join(["python", "/opt/agentos/render_cadquery.py", script, output])
        result = self.executor.run(command, 300)
        if result.exit_code or not destination.is_file():
            raise ToolError("Рендер не создал файл: " + result.format(300)[-1500:])
        return json.dumps({"path": destination.relative_to(self.ws.root).as_posix(),
                           "bytes": destination.stat().st_size}, ensure_ascii=False)

    def preview_mesh(self, path: str) -> str:
        """Подготовить читаемый вид ровно той сетки, которую получит пользователь."""
        source = self.ws.resolve(path)
        if source.suffix.lower() != ".stl" or not source.is_file():
            raise ToolError("Для контрольного превью нужен STL-файл в рабочей папке")
        relative = "_renders/mesh-preview.png"
        destination = self.ws.resolve(relative, writable=True)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.unlink(missing_ok=True)
        parts = ["blender", "--background", "--threads", "2", "--python-exit-code", "1",
                 "--python-expr", BLENDER_PREVIEW, "--",
                 "/work/" + source.relative_to(self.ws.root).as_posix(), "/work/" + relative]
        result = self.executor.run(shlex.join(parts), 120)
        if result.exit_code or result.timed_out or not self.ws.resolve(relative).is_file():
            raise ToolError("Контрольный рендер STL не создал PNG")
        return relative

    def render_asset(self, generator: str) -> None:
        """Собрать материал, превью и проверить импорт GLB одним запуском Blender."""
        with self.ws.open_file("build-asset.py", "w") as stream:
            stream.write(generator)
        command = shlex.join(["blender", "--background", "--factory-startup", "--threads", "2",
                              "--python-exit-code", "1", "--python", "/work/build-asset.py"])
        result = self.executor.run(command, 180)
        if result.timed_out:
            raise ToolError("Blender не закончил сборку за 180 секунд.")
        if result.exit_code or not self.ws.resolve("scene-report.json").is_file():
            raise ToolError("Blender не подтвердил сборку и повторный импорт GLB.")

    def inspect(self, args: InspectMeshArgs) -> str:
        source = self.ws.resolve(args.path)
        if source.suffix.lower() != ".stl" or not source.is_file():
            raise ToolError("Для проверки нужен STL-файл в рабочей папке")
        rel = "/work/" + source.relative_to(self.ws.root).as_posix()
        # T19.11: анализ идёт в контейнере 3D; хост передаёт текст скрипта и не импортирует его.
        result = self.executor.run(shlex.join(["python", "-c", MESH_REPORT, rel]), 300)
        if result.exit_code:
            raise ToolError("Геометрия не прочитана: " + result.format(300)[-1200:])
        return result.stdout.strip().splitlines()[-1]


def register_scene_tools(registry: ToolRegistry, scene: SceneTools) -> None:
    registry.register(Tool("render_scene", "Выполнить сценарий и получить PNG, STL или GLB в Docker.",
                           RenderSceneArgs, scene.render, risky=True))
    registry.register(Tool("inspect_mesh", "Проверить STL: габариты, замкнутость, ориентацию нормалей, "
                           "отверстия с диаметрами, полости и толщину стенок.",
                           InspectMeshArgs, scene.inspect))
