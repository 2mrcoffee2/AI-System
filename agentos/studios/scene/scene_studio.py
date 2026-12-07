"""Параметры вариантов, качество владельца и подготовка печатного результата."""

from __future__ import annotations

import json
import re
from random import Random
from secrets import randbelow
from typing import Literal
from uuid import uuid4

from pydantic import ConfigDict, Field

from ...tools.base import ToolError
from ...tools.workspace import Workspace
from .figurine import FigurineSettings, prepare_figurine
from .print_scene import inspect_print


class ProductRequest(FigurineSettings):
    model_config = ConfigDict(extra="forbid")
    action: Literal["inspect", "figurine"]
    repair_thin: bool = False
    project_id: str = Field(min_length=1, max_length=80)


def candidate_jobs(prompt, options, reference, count):
    group = uuid4().hex
    first_seed = randbelow(2**32-count)
    return [(prompt, "", options | {"candidate_group": group, "candidate_index": i+1, "candidate_total": count,
                                   "asset_seed": first_seed+i}, reference) for i in range(count)]


def candidate(options):
    if key := options.get("candidate_group"):
        return {"group": key, "index": options["candidate_index"], "total": options["candidate_total"],
                "seed": options["asset_seed"],
                **({"neural": True} if options.get("neural_provider") else {}),
                **({"kit": True} if options.get("character_engine") == "kit" else {})}
    return None


def shade_color(color, seed):
    """Мягкая вариация палитры для деталей без заданного цвета."""
    factor = Random(seed).uniform(.83, 1.15)
    return "#" + "".join(f"{min(255, round(int(color[i:i+2], 16)*factor)):02X}" for i in (1, 3, 5))


def vary_legacy(spec, job, prompt):
    values = {}
    if style := job.get("asset_style"):
        values["style"] = {"low": "low_poly", "mid": "rounded"}[style]
    if (seed := job.get("asset_seed")) is not None and not re.search(r"#[0-9a-f]{6}", prompt, re.IGNORECASE):
        values.update({key: shade_color(getattr(spec, key), seed+i)
                       for i, key in enumerate(("primary", "secondary", "accent"))})
    return spec.model_copy(update=values)


def owner_quality(db, task_id):
    row = db.execute("SELECT rating,updated,criteria,critic_delta FROM scene_ratings LEFT JOIN scene_rating_details USING(task_id) WHERE task_id=?", (task_id,)).fetchone()
    if row is None:
        return None
    return {"status": "assessed", "source": "owner", "rating": row["rating"],
            "average": row["rating"], "updated": row["updated"],
            **({"criteria": json.loads(row["criteria"])} if row["criteria"] and row["criteria"] != "null" else {}),
            **({"critic_delta": row["critic_delta"]} if row["critic_delta"] is not None else {})}


def prepare_product(artifacts, source, action, settings, cfg, stage):
    """Проверить копию исходника; печатный результат получает собственную версию."""
    stage("geometry", 1)
    work = Workspace(artifacts.root.parent / "scene-work")
    input_name = "input.glb" if action == "figurine" else "input.stl"
    with work.open_file(input_name, "wb") as stream:
        stream.write(source)
    if action == "figurine":
        report = prepare_figurine(work.root, input_name, cfg.sandbox, cfg.print, settings)
        names = {"model.stl": "figurine.stl", "model.3mf": "figurine.3mf", "print-report.json": "figurine-report.json"}
    else:
        report = inspect_print(work, input_name, cfg.sandbox, cfg.print, repair=settings.repair_thin)
        names = {"model.stl": report.get("repaired_mesh", input_name), "print-report.json": "print-report.json"}
        if report["3mf"]:
            names["model.3mf"] = report["3mf"]
    if not report.get("watertight") or report.get("normals") != "outward":
        raise ToolError("Подготовка товара требует замкнутую сетку с наружными нормалями.")
    stage("prepare_result", 1)
    for name, relative in names.items():
        with work.open_file(relative, "rb") as stream, artifacts.open_file(name, "wb") as output:
            output.write(stream.read())
    geometry = {key: report.get(key) for key in ("extents", "watertight", "normals", "shells", "holes", "wall")}
    return {"status": "geometry_only", "backend": "openscad", "files": list(names), "print": report["print"],
            "print_action": action, "geometry": geometry, "checks": report["checks"], "attempts": 1}


def variant_rows(db, project_id, group):
    rows = db.execute("""SELECT t.id,t.status,t.archived,j.options FROM tasks t
        JOIN panel_jobs j ON j.task_id=t.id
        WHERE t.project_id=? AND t.kind='scene' AND json_extract(j.options,'$.candidate_group')=?
        ORDER BY json_extract(j.options,'$.candidate_index') LIMIT 4""", (project_id, group))
    return [{"id": row["id"], "status": row["status"], "archived": bool(row["archived"]),
             **candidate(json.loads(row["options"]))} for row in rows]
