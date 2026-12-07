"""Собственные параметрические шаблоны OpenSCAD, размеры в миллиметрах."""

import json
import re
from dataclasses import dataclass
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    create_model,
    model_validator,
)


@dataclass(frozen=True)
class PrintDesign:
    schema: type[BaseModel]
    title: str
    source: str


def mm(default, low, high, title):
    return float, Field(
        default, ge=low, le=high, title=title, json_schema_extra={"unit": "мм"}
    )


def dimensions(width, depth, height):
    return {
        "width_mm": mm(width, 10, 240, "Ширина"),
        "depth_mm": mm(depth, 8, 240, "Глубина"),
        "height_mm": mm(height, 3, 200, "Высота"),
    }


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


def design(name, title, fields, source, clearance=None):
    @model_validator(mode="after")
    def fits(self):
        if clearance and not clearance(self):
            raise ValueError(
                "Параметры выходят за габариты детали или оставляют слишком тонкие перемычки."
            )
        return self

    schema = create_model(
        name, __base__=Parameters, __validators__={"fits": fits}, **fields
    )
    return PrintDesign(schema, title, source)


def tube(name, title, outside, inside, height):
    return design(
        name,
        title,
        {
            "outer_mm": mm(outside, 6, 120, "Внешний диаметр"),
            "inner_mm": mm(inside, 1, 110, "Диаметр отверстия"),
            "height_mm": mm(height, 1, 150, "Высота"),
        },
        """difference(){
                    cylinder(h=height_mm,d=outer_mm);
                    translate([0,0,-1]) cylinder(h=height_mm+2,d=inner_mm);
                  }""",
        lambda p: p.outer_mm - p.inner_mm >= 2,
    )


def shell(p):
    return (
        min(p.width_mm, p.depth_mm) - 2 * p.wall_mm >= 4
        and p.height_mm >= p.wall_mm + 3
    )


PRINT_DESIGNS = {
    "l-bracket": design(
        "LBracket",
        "L-кронштейн",
        {
            **dimensions(50, 30, 35),
            "wall_mm": mm(4, 2, 15, "Толщина"),
            "hole_mm": mm(5, 2, 15, "Диаметр отверстий"),
        },
        """difference(){
        union(){
          cube([width_mm,depth_mm,wall_mm]);
          cube([width_mm,wall_mm,height_mm]);
          for(x=[0,width_mm-wall_mm])
            translate([x,0,0]) rotate([90,0,90])
              linear_extrude(wall_mm) polygon([[0,0],[depth_mm,0],[0,height_mm]]);
        }
        for(x=[width_mm/4, 3*width_mm/4]){
          translate([x,depth_mm*.62,-1]) cylinder(h=wall_mm+2,d=hole_mm);
          translate([x,wall_mm+1,height_mm*.62]) rotate([90,0,0]) cylinder(h=wall_mm+2,d=hole_mm);
        }
    }""",
        lambda p: (
            min(p.depth_mm, p.height_mm) > p.wall_mm + p.hole_mm + 4
            and p.width_mm / 4 > p.wall_mm + p.hole_mm / 2 + 1
        ),
    ),
    "lidded-box": design(
        "LiddedBox",
        "Коробка с крышкой",
        {
            **dimensions(55, 35, 22),
            "wall_mm": mm(2, 1, 8, "Толщина стенки"),
            "clearance_mm": mm(0.35, 0.15, 1.5, "Зазор крышки"),
        },
        """difference(){
        cube([width_mm,depth_mm,height_mm]);
        translate([wall_mm,wall_mm,wall_mm])
          cube([width_mm-2*wall_mm,depth_mm-2*wall_mm,height_mm+1]);
    }
    translate([width_mm+4,0,0]) union(){
      cube([width_mm,depth_mm,wall_mm]);
      translate([wall_mm+clearance_mm,wall_mm+clearance_mm,wall_mm-.1])
        cube([width_mm-2*(wall_mm+clearance_mm),depth_mm-2*(wall_mm+clearance_mm),wall_mm]);
    }""",
        lambda p: (
            shell(p)
            and min(p.width_mm, p.depth_mm) > 2 * (p.wall_mm + p.clearance_mm) + 3
        ),
    ),
    "boss-enclosure": design(
        "BossEnclosure",
        "Корпус с бобышками",
        {
            **dimensions(65, 44, 24),
            "wall_mm": mm(2.5, 1, 8, "Толщина стенки"),
            "boss_mm": mm(8, 4, 16, "Диаметр бобышки"),
            "hole_mm": mm(3, 1, 9, "Диаметр под винт"),
        },
        """difference(){
        cube([width_mm,depth_mm,height_mm]);
        translate([wall_mm,wall_mm,wall_mm])
          cube([width_mm-2*wall_mm,depth_mm-2*wall_mm,height_mm+1]);
    }
    edge=wall_mm+boss_mm/2;
    for(x=[edge,width_mm-edge],y=[edge,depth_mm-edge]) translate([x,y,wall_mm-.2])
      difference(){
        cylinder(h=height_mm*.57,d=boss_mm);
        translate([0,0,wall_mm]) cylinder(h=height_mm,d=hole_mm);
      }
    """,
        lambda p: (
            shell(p)
            and p.boss_mm >= p.hole_mm + 2
            and min(p.width_mm, p.depth_mm) > 2 * p.wall_mm + 2 * p.boss_mm + 1
        ),
    ),
    "spacer": tube("Spacer", "Дистанционная проставка", 18, 8, 12),
    "washer": tube("Washer", "Шайба", 20, 8, 3),
    "hook": design(
        "Hook",
        "Крючок",
        {
            "outer_mm": mm(36, 15, 120, "Внешний диаметр"),
            "inner_mm": mm(23, 5, 100, "Внутренний диаметр"),
            "height_mm": mm(8, 3, 30, "Толщина"),
            "hole_mm": mm(4, 2, 12, "Крепёжное отверстие"),
        },
        """difference(){
        union(){
          linear_extrude(height_mm) rotate(45) difference(){
            circle(d=outer_mm);
            circle(d=inner_mm);
            translate([0,0]) square([outer_mm,outer_mm]);
          }
          translate([-outer_mm/2,-outer_mm*.31,0]) cube([outer_mm*.32,outer_mm*.75,height_mm]);
        }
        translate([-outer_mm*.37,outer_mm*.25,-1]) cylinder(h=height_mm+2,d=hole_mm);
    }""",
        lambda p: p.outer_mm > p.inner_mm + 5 and p.outer_mm * 0.24 > p.hole_mm,
    ),
    "clip": design(
        "Clip",
        "Клипса",
        {
            **dimensions(34, 18, 14),
            "wall_mm": mm(3, 1.5, 7, "Толщина лапок"),
        },
        """difference(){
        cube([width_mm,depth_mm,height_mm]);
        translate([wall_mm,-1,wall_mm]) cube([width_mm-2*wall_mm,depth_mm+2,height_mm+1]);
    }
    for(x=[0,width_mm-1.45*wall_mm])
      translate([x,0,height_mm-wall_mm]) cube([1.45*wall_mm,depth_mm,wall_mm]);
    """,
        lambda p: p.width_mm > 3 * p.wall_mm + 3 and p.height_mm > 2 * p.wall_mm,
    ),
    "phone-stand": design(
        "PhoneStand",
        "Подставка под телефон",
        {
            **dimensions(66, 73, 71),
            "wall_mm": mm(5, 3, 12, "Толщина опоры"),
        },
        """translate([0,0,0]) rotate([90,0,90]) linear_extrude(width_mm)
      polygon([[0,0],[depth_mm,0],[depth_mm,wall_mm],[depth_mm*.65,wall_mm],
               [depth_mm*.78,height_mm],[depth_mm*.64,height_mm],[depth_mm*.37,wall_mm],
               [wall_mm,wall_mm],[wall_mm,wall_mm*3],[0,wall_mm*3]]);
    """,
        lambda p: p.depth_mm >= 6 * p.wall_mm and p.height_mm > 3 * p.wall_mm,
    ),
    "cable-holder": design(
        "CableHolder",
        "Держатель кабеля",
        {
            **dimensions(35, 18, 12),
            "channel_mm": mm(6, 2, 30, "Диаметр канала"),
        },
        """difference(){
        cube([width_mm,depth_mm,height_mm]);
        translate([width_mm/2,depth_mm+1,height_mm])
          rotate([90,0,0]) cylinder(h=depth_mm+2,d=channel_mm);
    }""",
        lambda p: p.width_mm > p.channel_mm + 3 and p.height_mm > p.channel_mm / 2 + 1,
    ),
    "text-plate": design(
        "TextPlate",
        "Табличка с текстом",
        {
            **dimensions(70, 25, 3),
            "font_mm": mm(9, 3, 24, "Размер текста"),
            "label": (
                Annotated[
                    str, StringConstraints(pattern=r"^[A-Za-zА-Яа-яЁё0-9 ._!?-]{1,24}$")
                ],
                Field("AgentOS", title="Текст"),
            ),
        },
        """union(){
      cube([width_mm,depth_mm,height_mm]);
      translate([width_mm/2, depth_mm/2, height_mm-.1])
        linear_extrude(1) text(label,size=font_mm,font="DejaVu Sans",halign="center",valign="center");
    }""",
        lambda p: (
            bool(p.label.strip())
            and p.depth_mm >= p.font_mm * 1.4
            and p.width_mm >= len(p.label) * p.font_mm * 0.86 + 2
        ),
    ),
    "strap-clamp": design(
        "StrapClamp",
        "Зажим с прорезями",
        {
            **dimensions(32, 24, 8),
            "slot_mm": mm(4, 2, 16, "Ширина прорези"),
        },
        """difference(){
        cube([width_mm,depth_mm,height_mm]);
        for(x=[width_mm*.25,width_mm*.75])
          translate([x-slot_mm/2,depth_mm*.18,-1]) cube([slot_mm,depth_mm*.64,height_mm+2]);
    }""",
        lambda p: p.width_mm / 2 > p.slot_mm + 4,
    ),
    "bushing": tube("Bushing", "Втулка", 28, 14, 24),
    "gear": design(
        "Gear",
        "Зубчатое колесо",
        {
            "outer_mm": mm(54, 16, 130, "Наружный диаметр"),
            "hole_mm": mm(8, 2, 40, "Диаметр оси"),
            "height_mm": mm(7, 2, 24, "Толщина"),
            "teeth": (int, Field(16, ge=8, le=64, title="Число зубьев")),
        },
        """r=outer_mm/2;
    step=360/teeth;
    difference(){
      linear_extrude(height_mm) polygon([for(i=[0:teeth-1], j=[0:3])
        let(a=(i+[0,.25,.60,.85][j])*step, q=(j==0 || j==3) ? r*.83 : r)
        [q*cos(a),q*sin(a)]]);
      translate([0,0,-1]) cylinder(h=height_mm+2,d=hole_mm);
    }""",
        lambda p: p.outer_mm * 0.83 > p.hole_mm + 4,
    ),
    "pipe-mount": design(
        "PipeMount",
        "Крепление на трубу",
        {
            "width_mm": mm(62, 25, 140, "Ширина"),
            "depth_mm": mm(22, 8, 80, "Глубина"),
            "pipe_mm": mm(26, 8, 75, "Диаметр трубы"),
            "wall_mm": mm(4, 2, 14, "Толщина"),
            "hole_mm": mm(5, 2, 14, "Диаметр крепёжных отверстий"),
        },
        """difference(){
      union(){
        cube([width_mm,depth_mm,wall_mm]);
        translate([width_mm/2,depth_mm,wall_mm+pipe_mm/2])
          rotate([90,0,0]) cylinder(h=depth_mm,d=pipe_mm+2*wall_mm);
      }
      translate([width_mm/2,depth_mm+1,wall_mm+pipe_mm/2])
        rotate([90,0,0]) cylinder(h=depth_mm+2,d=pipe_mm);
      for(x=[hole_mm,width_mm-hole_mm])
        translate([x,depth_mm/2,-1]) cylinder(h=wall_mm+2,d=hole_mm);
    }""",
        lambda p: (
            p.width_mm >= p.pipe_mm + 2 * p.wall_mm + 3 * p.hole_mm + 2
            and p.depth_mm >= p.hole_mm + 3
        ),
    ),
    "round-flange": design(
        "RoundFlange",
        "Фланец",
        {
            "outer_mm": mm(40, 15, 150, "Наружный диаметр"),
            "pitch_mm": mm(30, 8, 130, "Окружность отверстий"),
            "hole_mm": mm(4, 2, 20, "Диаметр отверстий"),
            "height_mm": mm(6, 2, 25, "Толщина"),
        },
        """difference(){
        cylinder(h=height_mm,d=outer_mm);
        for(a=[0:90:270]) translate([pitch_mm/2*cos(a),pitch_mm/2*sin(a),-1])
          cylinder(h=height_mm+2,d=hole_mm);
    }""",
        lambda p: (
            p.outer_mm >= p.pitch_mm + p.hole_mm + 2 and p.pitch_mm >= 2 * p.hole_mm + 2
        ),
    ),
    "socket-knob": design(
        "SocketKnob",
        "Ручка с шестигранным гнездом",
        {
            "outer_mm": mm(32, 15, 110, "Диаметр"),
            "height_mm": mm(18, 8, 90, "Высота"),
            "hex_mm": mm(7, 3, 30, "Размер под ключ"),
            "socket_mm": mm(8, 2, 45, "Глубина гнезда"),
        },
        """difference(){
        cylinder(h=height_mm,d=outer_mm);
        translate([0,0,height_mm-socket_mm]) cylinder(h=socket_mm+1,d=hex_mm/cos(30),$fn=6);
    }""",
        lambda p: p.height_mm > p.socket_mm + 1 and p.outer_mm > p.hex_mm * 1.16 + 3,
    ),
    "leveling-foot": design(
        "LevelingFoot",
        "Опора с глухим отверстием",
        {
            "outer_mm": mm(30, 12, 120, "Диаметр"),
            "height_mm": mm(20, 8, 100, "Высота"),
            "hole_mm": mm(8, 2, 35, "Диаметр отверстия"),
            "socket_mm": mm(12, 2, 70, "Глубина отверстия"),
        },
        """difference(){
        cylinder(h=height_mm,d=outer_mm);
        translate([0,0,height_mm-socket_mm]) cylinder(h=socket_mm+1,d=hole_mm);
    }""",
        lambda p: p.height_mm >= p.socket_mm + 2 and p.outer_mm >= p.hole_mm + 4,
    ),
    "hose-adapter": design(
        "HoseAdapter",
        "Переходник шланга",
        {
            "large_mm": mm(36, 8, 120, "Большой проход"),
            "small_mm": mm(28, 5, 110, "Малый проход"),
            "height_mm": mm(45, 18, 170, "Длина"),
            "wall_mm": mm(2, 1, 8, "Стенка"),
        },
        """difference(){
        rotate_extrude() polygon([
          [0,0],[large_mm/2+wall_mm,0],[large_mm/2+wall_mm,height_mm*.3],
          [small_mm/2+wall_mm,height_mm*.7],[small_mm/2+wall_mm,height_mm],[0,height_mm]]);
        rotate_extrude() polygon([
          [0,-1],[large_mm/2,-1],[large_mm/2,height_mm*.3],
          [small_mm/2,height_mm*.7],[small_mm/2,height_mm+1],[0,height_mm+1]]);
    }""",
        lambda p: p.large_mm >= p.small_mm + 1,
    ),
}


def print_source(template_id, parameters):
    fields = parameters.model_dump()
    if any(
        isinstance(value, str)
        and not re.fullmatch(r"[A-Za-zА-Яа-яЁё0-9 ._!?-]{1,24}", value)
        for value in fields.values()
    ):
        raise ValueError("Проверьте текст таблички.")
    values = "".join(
        f"{key} = {json.dumps(value, ensure_ascii=False, allow_nan=False)};\n"
        for key, value in fields.items()
    )
    return (
        f"// AgentOS {template_id} v1, mm\n$fn = 64;\n"
        + values
        + PRINT_DESIGNS[template_id].source
    ).encode()
