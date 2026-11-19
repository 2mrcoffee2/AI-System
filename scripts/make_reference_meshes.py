"""Эталонные STL для тестов геометрии (T19.11): строятся в agentos-sandbox:3d, без сети.

  plate_two_holes.stl  — пластина 40×20×5 мм, сквозные отверстия Ø5 и Ø8 по Z
  blind_hole.stl       — блок 20×20×10 мм, глухое отверстие Ø6 глубиной 7 мм сверху
  hollow_box.stl       — куб 30 мм со стенкой 2 мм и закрытой полостью
  plate_inverted.stl   — пластина с отверстиями, грани перевёрнуты (нормали внутрь)
  plate_open.stl       — пластина с отверстиями без одной грани (незамкнутая)

Запуск (нужен Docker и образ agentos-sandbox:3d): python scripts/make_reference_meshes.py
"""

from __future__ import annotations

import shlex
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agentos.tools import DockerExecutor, Workspace

SCAD = {
    "plate_two_holes": "difference(){cube([40,20,5]);"
                       "translate([10,10,-1])cylinder(d=5,h=7,$fn=96);"
                       "translate([28,10,-1])cylinder(d=8,h=7,$fn=96);}",
    "blind_hole": "difference(){cube([20,20,10]);translate([10,10,3])cylinder(d=6,h=8,$fn=96);}",
    "hollow_box": "difference(){cube(30,center=true);cube(26,center=true);}",
}
DERIVED = ("import trimesh\n"
           "m = trimesh.load('/work/plate_two_holes.stl', force='mesh')\n"
           "inverted = m.copy(); inverted.invert(); inverted.export('/work/plate_inverted.stl')\n"
           "opened = m.copy(); opened.update_faces([i != 0 for i in range(len(opened.faces))])\n"
           "opened.remove_unreferenced_vertices(); opened.export('/work/plate_open.stl')\n")


def main() -> int:
    target = ROOT / "tests" / "data" / "meshes"
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="agentos-meshes-") as directory:
        ws = Workspace(directory)
        executor = DockerExecutor(ws, "agentos-sandbox:3d")
        for name, source in SCAD.items():
            with ws.open_file(name + ".scad", "w") as stream:
                stream.write(source + "\n")
            result = executor.run(shlex.join(["openscad", "-o", f"/work/{name}.stl", f"/work/{name}.scad"]), 300)
            if result.exit_code:
                print(result.format(300))
                return 1
        result = executor.run(shlex.join(["python", "-c", DERIVED]), 120)
        if result.exit_code:
            print(result.format(120))
            return 1
        for path in sorted(Path(directory).glob("*.stl")):
            (target / path.name).write_bytes(path.read_bytes())
            print(path.name, path.stat().st_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
