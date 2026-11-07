"""Рендер и проверка 3D-геометрии внутри Docker без сети."""

from __future__ import annotations

import json
from pathlib import Path
import shlex

from pydantic import BaseModel, Field

from .tools.base import Tool, ToolError, ToolRegistry
from .tools.sandbox import DockerExecutor
from .tools.workspace import Workspace


class RenderSceneArgs(BaseModel):
    script: str = Field(description="Относительный путь к сценарию в рабочей папке")
    backend: str = Field(pattern="^(blender|openscad|cadquery)$")
    format: str = Field(default="png", pattern="^(png|stl|glb)$")


class InspectMeshArgs(BaseModel):
    path: str = Field(description="Относительный путь к STL в рабочей папке")


class SceneTools:
    def __init__(self, ws: Workspace, executor: DockerExecutor):
        if executor.allow_network or executor.image != "agentos-sandbox:3d":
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
        destination = self.ws.resolve(f"_renders/{source.stem}.{args.format}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        script = "/work/" + source.relative_to(self.ws.root).as_posix()
        output = "/work/" + destination.relative_to(self.ws.root).as_posix()
        if args.backend == "blender":
            parts = ["blender", "--background", "--threads", "2", "--python",
                     "/opt/agentos/render_blender.py", "--", script, output]
        elif args.backend == "openscad":
            parts = ["xvfb-run", "-a", "openscad", "-o", output, script]
        else:
            parts = ["python", "/opt/agentos/render_cadquery.py", script, output]
        result = self.executor.run(shlex.join(parts), 300)
        if result.exit_code or not destination.is_file():
            raise ToolError("Рендер не создал файл: " + result.format(300)[-1500:])
        return json.dumps({"path": destination.relative_to(self.ws.root).as_posix(),
                           "bytes": destination.stat().st_size}, ensure_ascii=False)

    def inspect(self, args: InspectMeshArgs) -> str:
        source = self.ws.resolve(args.path)
        if source.suffix.lower() != ".stl" or not source.is_file():
            raise ToolError("Для проверки нужен STL-файл в рабочей папке")
        rel = "/work/" + source.relative_to(self.ws.root).as_posix()
        code = ("import json,sys,trimesh; m=trimesh.load(sys.argv[1],force='mesh'); "
                "print(json.dumps({'bbox':m.bounds.tolist(),'extents':m.extents.tolist(),"
                "'watertight':bool(m.is_watertight),'faces':len(m.faces)}))")
        result = self.executor.run(shlex.join(["python", "-c", code, rel]), 120)
        if result.exit_code:
            raise ToolError("Геометрия не прочитана: " + result.format(120)[-1200:])
        return result.stdout.strip()


def register_scene_tools(registry: ToolRegistry, scene: SceneTools) -> None:
    registry.register(Tool("render_scene", "Выполнить сценарий и получить PNG, STL или GLB в Docker.",
                           RenderSceneArgs, scene.render, risky=True))
    registry.register(Tool("inspect_mesh", "Проверить габариты, число граней и замкнутость STL.",
                           InspectMeshArgs, scene.inspect))
