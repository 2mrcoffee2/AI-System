"""Встроенные параметрические сцены, запускаемые без модели Ollama."""

import json

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .scene_pipeline import SceneResult
from .scene_source import SCAD_NAME, source_files
from .scene_tools import InspectMeshArgs, RenderSceneArgs, SceneTools
from .tools.base import ToolError
from .tools.sandbox import DockerExecutor
from .tools.workspace import Workspace

TEMPLATE_ID = "organizer"
TEMPLATE_VERSION = 1
TEMPLATE_TITLE = "Прямоугольный органайзер"


class OrganizerParameters(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    compartments: int = Field(3, ge=1, le=8, title="Число отсеков")
    width_mm: int = Field(120, ge=40, le=240, title="Ширина", json_schema_extra={"unit": "мм"})
    depth_mm: int = Field(70, ge=30, le=160, title="Глубина", json_schema_extra={"unit": "мм"})
    height_mm: int = Field(30, ge=15, le=100, title="Высота", json_schema_extra={"unit": "мм"})
    wall_mm: int = Field(3, ge=1, le=8, title="Толщина стенки", json_schema_extra={"unit": "мм"})
    bottom_mm: int = Field(3, ge=1, le=8, title="Толщина дна", json_schema_extra={"unit": "мм"})

    @model_validator(mode="after")
    def check_clearance(self):
        if self.width_mm - (self.compartments + 1) * self.wall_mm < 10 * self.compartments:
            raise ValueError("Ширина каждого отсека должна быть не меньше 10 мм.")
        if self.depth_mm - 2 * self.wall_mm < 10 or self.height_mm - self.bottom_mm < 5:
            raise ValueError("Внутренняя глубина должна быть не меньше 10 мм, полезная высота — не меньше 5 мм.")
        return self


class TemplateChanges(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    project_id: str | None = Field(max_length=80)
    parameters: dict[str, int] = Field(max_length=6)


class TemplateStart(TemplateChanges):
    template_id: str = Field(max_length=48)
    template_version: int


def catalog():
    return [{"id": TEMPLATE_ID, "version": TEMPLATE_VERSION, "title": TEMPLATE_TITLE,
             "schema": OrganizerParameters.model_json_schema(),
             "hint": "Отсек должен быть не уже 10 мм. Внутренняя глубина ≥ 10 мм, полезная высота ≥ 5 мм."}]


def supported(template):
    return bool(template and template.get("id") == TEMPLATE_ID and template.get("version") == TEMPLATE_VERSION)


def template_record(parameters, parent=None):
    return {"id": TEMPLATE_ID, "version": TEMPLATE_VERSION, "parameters": parameters.model_dump(),
            "parent_task_id": parent}


ORGANIZER_V1 = """slot_width = (width_mm - (compartments + 1) * wall_mm) / compartments;
difference() {
    cube([width_mm, depth_mm, height_mm]);
    for (i = [0 : compartments - 1])
        translate([wall_mm + i * (wall_mm + slot_width), wall_mm, bottom_mm])
            cube([slot_width, depth_mm - 2 * wall_mm, height_mm - bottom_mm + 1]);
}
"""


def organizer_source(parameters):
    """Вывести только объявленные имена и проверенные целые числа."""
    assignments = "".join(f"{name} = {value};\n" for name, value in parameters.model_dump().items())
    return ("// AgentOS organizer v1\n" + assignments + "\n" + ORGANIZER_V1).encode("utf-8")


def render_organizer(template, workspace, sandbox, stage):
    if not supported(template):
        raise ValueError("Версия шаблона недоступна.")
    parameters = OrganizerParameters.model_validate(template["parameters"])
    work = Workspace(workspace)
    source = organizer_source(parameters)
    files = source_files(work.root)
    files.write(SCAD_NAME, source)
    scene = SceneTools(work, DockerExecutor(work, "agentos-sandbox:3d", sandbox.memory, sandbox.cpus, False))
    stage("openscad_verify", 1)
    mesh = json.loads(scene.render(RenderSceneArgs(script=SCAD_NAME, backend="openscad", format="stl")))["path"]
    stage("render", 1)
    image = json.loads(scene.render(RenderSceneArgs(script=SCAD_NAME, backend="openscad", format="png")))["path"]
    stage("geometry", 1)
    geometry = json.loads(scene.inspect(InspectMeshArgs(path=mesh)))
    expected = (parameters.width_mm, parameters.depth_mm, parameters.height_mm)
    measured = geometry.get("extents") or []
    if (not geometry.get("watertight") or len(measured) != 3
            or any(not abs(value - size) <= 0.01 for value, size in zip(measured, expected, strict=True))
            or files.read(SCAD_NAME) != source):
        raise ToolError("Геометрия шаблона или исходник не совпадают с принятой версией.")
    checks = {**(geometry.get("checks") or {}),
              "vision": {"status": "unavailable", "detail": "Шаблон проверен по геометрии"}}
    return SceneResult("geometry_only", 1, work.root, mesh, image, "", geometry, checks, source=source)
