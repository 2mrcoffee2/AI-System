"""Встроенные параметрические сцены, запускаемые без модели Ollama."""

import json
import re

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ...tools.base import ToolError
from ...tools.sandbox import DockerExecutor
from ...tools.workspace import Workspace
from .print_templates import PRINT_DESIGNS, print_source
from .scene_pipeline import SceneResult
from .scene_source import SCAD_NAME, source_files
from .scene_tools import InspectMeshArgs, RenderSceneArgs, SceneTools

TEMPLATE_ID = "organizer"
TEMPLATE_VERSION = 1
TEMPLATE_TITLE = "Прямоугольный органайзер"
PLATE_ID = "mounting-plate"
PLATE_TITLE = "Монтажная пластина · два сквозных отверстия"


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


class PlateParameters(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    width_mm: int = Field(80, ge=24, le=240, title="Ширина", json_schema_extra={"unit": "мм"})
    depth_mm: int = Field(36, ge=12, le=160, title="Глубина", json_schema_extra={"unit": "мм"})
    height_mm: int = Field(6, ge=2, le=25, title="Толщина", json_schema_extra={"unit": "мм"})
    spacing_mm: int = Field(48, ge=8, le=220, title="Межосевое расстояние", json_schema_extra={"unit": "мм"})
    diameter_mm: int = Field(6, ge=2, le=30, title="Диаметр двух отверстий", json_schema_extra={"unit": "мм"})

    @model_validator(mode="after")
    def check_clearance(self):
        if (self.spacing_mm < self.diameter_mm + 4 or self.depth_mm < self.diameter_mm + 4
                or self.width_mm < self.spacing_mm + self.diameter_mm + 4):
            raise ValueError("Оставьте не меньше 2 мм до края и 4 мм между отверстиями.")
        return self


VERSIONS = {
    TEMPLATE_ID: (OrganizerParameters, TEMPLATE_TITLE,
                  "Отсек должен быть не уже 10 мм. Внутренняя глубина ≥ 10 мм, полезная высота ≥ 5 мм."),
    PLATE_ID: (PlateParameters, PLATE_TITLE, "Оба отверстия идут насквозь по оси Z. Размеры указаны в миллиметрах."),
    **{key: (item.schema, item.title, "Размеры в миллиметрах.") for key, item in PRINT_DESIGNS.items()},
}


class TemplateChanges(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    project_id: str | None = Field(max_length=80)
    parameters: dict[str, int | float | str] = Field(max_length=12)


class TemplateStart(TemplateChanges):
    template_id: str = Field(max_length=48)
    template_version: int


def catalog(*, expanded=False):
    return [{"id": key, "version": TEMPLATE_VERSION, "title": title, "schema": schema.model_json_schema(),
             "hint": hint} for key, (schema, title, hint) in VERSIONS.items()
            if expanded or key in {TEMPLATE_ID, PLATE_ID}]


def supported(template):
    return bool(template and template.get("id") in VERSIONS and template.get("version") == TEMPLATE_VERSION)


def template_record(parameters, parent=None, template_id=TEMPLATE_ID):
    return {"id": template_id, "version": TEMPLATE_VERSION, "parameters": parameters.model_dump(),
            "parent_task_id": parent}


def plate_from_dimensions(prompt, dimensions, holes, diameter):
    """Преобразовать явные размеры двухотверстной пластины в параметры шаблона."""
    if (not dimensions or holes != 2 or diameter is None
            or not re.search(r"\bplate\b|пластин", prompt, re.IGNORECASE)):
        return None
    match = re.search(r"(?:hole spacing|межосевое расстояние)\s*[:=]?\s*(\d+)\s*(?:mm|мм)\b", prompt, re.IGNORECASE)
    if not match or not all(value.is_integer() for value in (*dimensions, diameter)):
        return None
    width, depth, thickness = map(int, dimensions)
    return {"width_mm": width, "depth_mm": depth, "height_mm": thickness,
            "spacing_mm": int(match[1]), "diameter_mm": int(diameter)}


ORGANIZER_V1 = """slot_width = (width_mm - (compartments + 1) * wall_mm) / compartments;
difference() {
    cube([width_mm, depth_mm, height_mm]);
    for (i = [0 : compartments - 1])
        translate([wall_mm + i * (wall_mm + slot_width), wall_mm, bottom_mm])
            cube([slot_width, depth_mm - 2 * wall_mm, height_mm - bottom_mm + 1]);
}
"""

PLATE_V1 = """$fn = 64;
difference() {
    cube([width_mm, depth_mm, height_mm]);
    for (x = [-1, 1])
        translate([width_mm/2 + x*spacing_mm/2, depth_mm/2, -1])
            cylinder(h=height_mm+2, d=diameter_mm);
}
"""


def organizer_source(parameters):
    """Вывести только объявленные имена и проверенные целые числа."""
    assignments = "".join(f"{name} = {value};\n" for name, value in parameters.model_dump().items())
    return ("// AgentOS organizer v1\n" + assignments + "\n" + ORGANIZER_V1).encode("utf-8")


def render_organizer(template, workspace, sandbox, stage):
    if not supported(template):
        raise ValueError("Версия шаблона недоступна.")
    template_id = template["id"]
    parameters = VERSIONS[template_id][0].model_validate(template["parameters"])
    work = Workspace(workspace)
    if template_id == PLATE_ID:
        assignments = "".join(f"{name} = {value};\n" for name, value in parameters.model_dump().items())
        source = ("// AgentOS mounting plate v1, mm\n" + assignments + "\n" + PLATE_V1).encode("utf-8")
    elif template_id in PRINT_DESIGNS:
        source = print_source(template_id, parameters)
    else:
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
    expected = ((parameters.width_mm, parameters.depth_mm, parameters.height_mm)
                if template_id in {PLATE_ID, TEMPLATE_ID} else None)
    measured = geometry.get("extents") or []
    if (not geometry.get("watertight") or len(measured) != 3
            or expected is not None and any(not abs(value - size) <= 0.01 for value, size in zip(measured, expected, strict=True))
            or files.read(SCAD_NAME) != source):
        raise ToolError("Геометрия шаблона или исходник не совпадают с принятой версией.")
    if template_id == PLATE_ID:
        holes = geometry.get("holes") or []
        if (geometry.get("shells") != 1 or len(holes) != 2
                or any(hole["kind"] != "through" or hole["axis"] != "Z"
                       or abs(hole["diameter_mm"] - parameters.diameter_mm) > .2 for hole in holes)
                or abs(abs(holes[1]["center"][0] - holes[0]["center"][0]) - parameters.spacing_mm) > .05):
            raise ToolError("Проверка не подтвердила две сквозные цилиндрические выемки.")
    checks = {**(geometry.get("checks") or {}),
              "vision": {"status": "unavailable", "detail": "Шаблон проверен по геометрии"}}
    return SceneResult("geometry_only", 1, work.root, mesh, image, "", geometry, checks, source=source)
