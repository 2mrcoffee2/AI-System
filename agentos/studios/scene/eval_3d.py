"""F3.1: набор качества 3D-персонажей — рендеры, contact sheet и таблица оценок.

Валидность (замкнутость, повторный импорт GLB, число треугольников) уже измеряется
в `scene_asset`/`blender_asset`. Здесь измеряется другое: насколько модель похожа на
то, что просили. Оценку ставит визуальная модель Ollama (роль `vision`, если она
установлена) и владелец — поле `owner` в таблице заполняется руками.

Прогон без Docker и Ollama: `--dry-run` печатает план и пишет пустую таблицу.
"""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Annotated, Literal

from PIL import Image, ImageDraw, ImageFont, ImageOps
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, create_model

from ...core.router import StructuredOutputError
from ...tools.workspace import Workspace
from .character_kit import KIT_FILES, prepare_kit, render_kit
from .eval_print import render_print_request
from .prop_scene import PROP_FILES, prepare_prop, render_prop
from .scene_asset import (
    ASSET_FILES,
    CRITERIA,
    CRITERION_KEYS,
    build_asset_spec,
    quality_state,
    render_asset,
)
from .scene_pipeline import vision_available
from .scene_tools import ASSET_IMAGE

Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{2,39}$")]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]

# Четыре вида: три ортогональных плюс 3/4. preview.png уже строится с направления 3/4,
# back.png blender_asset рисует только по запросу (data["views"]).
VIEWS = (("front", "front.png"), ("side", "side.png"), ("back", "back.png"), ("three_quarter", "preview.png"))
VIEW_NAMES = tuple(name for name, _ in VIEWS)
CELL = 196
GUTTER = 8
LABEL_WIDTH = 150
SHEET_NAME = "contact-sheet.png"
TABLE_NAME = "scores.json"
VISION_TOKEN_BUDGET = 1400


class Eval3DRequest(BaseModel):
    """Один фиксированный запрос набора."""

    model_config = ConfigDict(extra="forbid")

    id: Identifier
    prompt: Label
    mode: Literal["character", "prop", "print"] = "character"
    features: list[Label] = Field(default_factory=list, max_length=8)
    expect: list[Label] = Field(default_factory=list, max_length=8)
    note: str = ""
    # H.5: необязательное референсное фото (путь относительно evals/3d/) для fidelity.
    # Набор запросов менять нельзя — это только возможность для будущих запросов.
    reference: str | None = None
    dimensions_mm: tuple[float, float, float] | None = None
    template_id: str | None = None
    template_parameters: dict[str, int | float | str] = Field(default_factory=dict)


def quality_score_model() -> type[BaseModel]:
    """Схема ответа визуальной модели: по одному целому 1–5 на каждый критерий."""
    fields = {key: (int, Field(ge=1, le=5, description=title)) for key, title in CRITERIA}
    fields["comment"] = (str, Field(default="", max_length=400))
    return create_model("QualityScore", __config__=ConfigDict(extra="forbid"), **fields)


QualityScore = quality_score_model()


Defect = Literal["present", "absent", "uncertain"]


class DefectChecklist(BaseModel):
    model_config = ConfigDict(extra="forbid")

    extra_or_missing_limbs: Defect
    tears: Defect
    floating_parts: Defect
    distorted_face: Defect


class KitQualityScore(DefectChecklist):
    overall: int = Field(ge=1, le=5)
    comment: str = Field(max_length=240)


def load_requests(path: str | Path) -> list[Eval3DRequest]:
    """Прочитать evals/3d/requests.json с проверкой уникальности идентификаторов."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    requests = [Eval3DRequest.model_validate(item) for item in data["requests"]]
    if not requests:
        raise ValueError("Набор пуст")
    duplicates = {item.id for item in requests if sum(other.id == item.id for other in requests) > 1}
    if duplicates:
        raise ValueError("Повторяющиеся идентификаторы запросов: " + ", ".join(sorted(duplicates)))
    return requests


def runs_on(request, path):
    if path == "run2":
        return request.mode in {"prop", "print"}
    return request.mode != "print" and (path != "kit" or request.mode == "character")


def dry_run(requests: list[Eval3DRequest], *, image: str = ASSET_IMAGE, vision: bool = False, path="legacy") -> list[str]:
    """План прогона без модели и Docker: что будет собрано и чем оценено."""
    lines = [(f"запросов={len(requests)} образ={image} виды={', '.join(VIEW_NAMES)} "
              f"критериев={len(CRITERION_KEYS)} оценка vision={'да' if vision else 'нет'}")]
    for request in requests:
        if not runs_on(request, path):
            lines.append(f"{request.id}: режим={request.mode}, запланировано, без запуска")
            continue
        count = {"character": len(KIT_FILES), "prop": len(PROP_FILES), "print": 8}[request.mode]
        if path == "legacy":
            count = len(ASSET_FILES) + 1
        lines.append(f"{request.id}: режим={request.mode} признаков={len(request.features)} "
                     f"ожиданий={len(request.expect)} файлов={count} "
                     f"запрос={request.prompt!r}")
    rendered = sum(runs_on(request, path) for request in requests)
    lines.append(f"итог: {SHEET_NAME} — {rendered} строк × {len(VIEWS)} вида, и {TABLE_NAME}")
    return lines


def blank_scores() -> dict:
    """Пустая оценка владельца: все критерии не заполнены."""
    return {key: None for key in CRITERION_KEYS}


def average(scores: dict | None) -> float | None:
    """Среднее по полному набору критериев; неполный набор — не оценка."""
    state = quality_state(scores)
    return state["average"]


def vision_value(scores):
    if scores and "overall" in scores:
        return scores["overall"]
    return average(scores)


def score_row(request: Eval3DRequest, *, status: str, views: dict | None = None,
              report: dict | None = None, vision: dict | None = None,
              owner: dict | None = None, error: str = "") -> dict:
    """Одна строка таблицы: что отрендерено, что измерено (validity) и какие оценки.

    Качество строки считается только по оценке владельца: `vision` — подсказка.
    """
    report = report or {}
    owner = {**blank_scores(), **{key: (owner or {}).get(key) for key in CRITERION_KEYS}}
    return {"id": request.id, "prompt": request.prompt, "mode": request.mode,
            "expect": list(request.expect), "note": request.note, "status": status,
            "dimensions_requested_mm": request.dimensions_mm,
            "views": {name: (views or {}).get(name) for name in VIEW_NAMES},
            "validity": {"triangles": report.get("triangles"), "roundtrip": bool(report.get("roundtrip")),
                         "checks": (report.get("validity") or {}).get("checks"),
                         "status": (report.get("validity") or {}).get("status"),
                         "body": report.get("body"), "rig_quality": report.get("rig_quality"),
                         "dimensions_m": report.get("dimensions_m"),
                         "unsupported": (report.get("spec") or {}).get("unsupported")},
            "quality": quality_state(owner, source="owner"),
            "coverage": report.get("coverage"), "interpreter": report.get("interpreter"),
            "lods": report.get("lods"), "print": report.get("print"),
            "template": report.get("template"), "shells": report.get("shells"),
            "interpreter_fallback": report.get("interpreter_fallback"),
            "vision": vision, "vision_average": vision_value(vision),
            # H.5: подсказка рядом с vision_average и оценкой владельца, не замена им.
            "fidelity": report.get("fidelity"),
            "owner": owner, "owner_comment": "", "error": error}


def rescore(data: dict) -> dict:
    """Пересчитать качество и агрегаты после того, как владелец заполнил owner."""
    rows = []
    for row in data.get("rows", []):
        owner = {**blank_scores(), **{key: (row.get("owner") or {}).get(key) for key in CRITERION_KEYS}}
        rows.append({**row, "owner": owner, "quality": quality_state(owner, source="owner"),
                     "vision_average": vision_value(row.get("vision"))})
    return {**data, **table(rows, sheet=data.get("contact_sheet")), "created": data.get("created"),
            "rescored": datetime.now(UTC).isoformat(timespec="seconds")}


def table(rows: list[dict], *, sheet: str | None = SHEET_NAME) -> dict:
    """Таблица оценок целиком; агрегаты считаются только по заполненным строкам."""
    assessed = [row for row in rows if row["quality"]["status"] == "assessed"]
    return {"created": datetime.now(UTC).isoformat(timespec="seconds"),
            "criteria": [{"key": key, "title": title} for key, title in CRITERIA],
            "views": list(VIEW_NAMES), "contact_sheet": sheet,
            "rendered": sum(row["status"] == "rendered" for row in rows),
            "requests": len(rows),
            "average": round(sum(row["quality"]["average"] for row in assessed) / len(assessed), 2)
            if assessed else None,
            "vision_average": round(sum(scored) / len(scored), 2)
            if (scored := [row["vision_average"] for row in rows if row.get("vision_average")]) else None,
            # H.5: подсказка рядом с vision_average и оценкой владельца, не замена им.
            "fidelity_average": round(sum(ious) / len(ious), 4)
            if (ious := [row["fidelity"]["silhouette_iou"] for row in rows
                        if row.get("fidelity")]) else None,
            "owner_pending": [row["id"] for row in rows
                              if row["status"] != "planned" and any(value is None for value in row["owner"].values())],
            "rows": rows}


def write_table(data: dict, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def _font(size: int) -> ImageFont.ImageFont:
    for name in ("DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _cell(path: Path | None) -> Image.Image:
    """Один кадр вида, вписанный в квадрат; пропуск рисуется серой плашкой."""
    frame = Image.new("RGB", (CELL, CELL), (32, 32, 32))
    if path is None or not Path(path).is_file():
        draw = ImageDraw.Draw(frame)
        draw.rectangle((0, 0, CELL - 1, CELL - 1), outline=(96, 96, 96))
        draw.text((CELL // 2, CELL // 2), "no render", fill=(168, 168, 168), font=_font(13), anchor="mm")
        return frame
    with Image.open(path) as source:
        fitted = ImageOps.contain(source.convert("RGB"), (CELL, CELL), method=Image.Resampling.LANCZOS)
    frame.paste(fitted, ((CELL - fitted.width) // 2, (CELL - fitted.height) // 2))
    return frame


def contact_sheet(rows: list[dict], path: str | Path, root: str | Path, *, names=VIEW_NAMES, title="evals/3d") -> Path:
    """Один PNG: строка на запрос, столбец на вид. Подписи латиницей — шрифт любой.

    rows — строки `score_row`; пути видов берутся относительно root.
    """
    root = Path(root)
    font, head = _font(13), _font(15)
    width = LABEL_WIDTH + len(names) * (CELL + GUTTER)
    height = 28 + len(rows) * (CELL + GUTTER)
    sheet = Image.new("RGB", (width, height), (18, 18, 18))
    draw = ImageDraw.Draw(sheet)
    draw.text((8, 8), title, fill=(230, 230, 230), font=head)
    for column, name in enumerate(names):
        draw.text((LABEL_WIDTH + column * (CELL + GUTTER) + CELL // 2, 14), name,
                  fill=(198, 198, 198), font=font, anchor="mm")
    for index, row in enumerate(rows):
        top = 28 + index * (CELL + GUTTER)
        draw.text((8, top + 6), row["id"][:22], fill=(230, 230, 230), font=font)
        triangles = (row.get("validity") or {}).get("triangles")
        draw.text((8, top + 24), f"{triangles} tri" if triangles else row["status"],
                  fill=(150, 150, 150), font=font)
        for column, name in enumerate(names):
            relative = (row.get("views") or {}).get(name)
            sheet.paste(_cell(root / relative if relative else None),
                        (LABEL_WIDTH + column * (CELL + GUTTER), top))
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(target, "PNG")
    return target


def view_strip(row: dict, root: str | Path) -> bytes:
    """Четыре вида одного запроса в одном кадре — это и уходит визуальной модели."""
    root = Path(root)
    strip = Image.new("RGB", (len(VIEWS) * (CELL + GUTTER), CELL), (18, 18, 18))
    for column, name in enumerate(VIEW_NAMES):
        relative = (row.get("views") or {}).get(name)
        strip.paste(_cell(root / relative if relative else None), (column * (CELL + GUTTER), 0))
    buffer = BytesIO()
    strip.save(buffer, "PNG")
    return buffer.getvalue()


def vision_prompt(request: Eval3DRequest) -> str:
    criteria = "; ".join(f"{key} — {title}" for key, title in CRITERIA)
    return ("One image with four views of the same 3D model, left to right: "
            + ", ".join(VIEW_NAMES) + ". The model was built from this request: "
            + request.prompt + (("\nRequired details: " + "; ".join(request.features)) if request.features else "")
            + (("\nExpected to be visible: " + "; ".join(request.expect)) if request.expect else "")
            + "\nScore each criterion from 1 to 5, where 1 is unusable, 3 is usable after manual rework, "
              "5 is usable as is. Criteria: " + criteria
            + ". Judge only what the views show; absent detail is a low score, not a guess. "
              "Return JSON by the schema, with one short Russian sentence in comment.")


def score_with_vision(row: dict, request: Eval3DRequest, router, root: str | Path,
                      model_manager=None, *, path="legacy") -> dict | None:
    """Оценка четырёх видов визуальной моделью Ollama. Без роли vision — None."""
    if not vision_available(router):
        return None
    if model_manager:
        model_manager.switch("vision")
    image = base64.b64encode(view_strip(row, root)).decode("ascii")
    if path == "kit":
        prompt = ("Review this 3D game character from four views: front, side, back, 3/4. "
                  f"Requested: {request.prompt}\n"
                  "Return only a JSON object with overall (integer 1–5), extra_or_missing_limbs, "
                  "tears (gaps or tears), floating_parts, distorted_face, and one brief comment in Russian. "
                  "Use present only if the named defect is visible, absent if it is absent, uncertain if occluded. "
                  "A score of 1 is unusable, 3 needs rework, 5 is usable as is.")
        response = router.chat("vision", [{"role": "user", "content": prompt, "images": [image]}],
                               think=True, num_predict=2800, max_retries=0)
        start = response.content.find("{")
        if start < 0:
            raise ValueError("Визуальная модель не выдала JSON чек-листа.")
        data, _end = json.JSONDecoder().raw_decode(response.content[start:])
        score = KitQualityScore.model_validate(data).model_dump()
        return {"overall": score.pop("overall"), "comment": score.pop("comment"), "defects": score}
    parsed = router.chat("vision", [{"role": "user", "content": vision_prompt(request), "images": [image]}],
                         schema=QualityScore, think=False, num_predict=VISION_TOKEN_BUDGET).parsed
    return parsed.model_dump()


def render_request(request: Eval3DRequest, out_dir: str | Path, work_dir: str | Path,
                   router, sandbox, stage=lambda *args: None, requests_root: str | Path | None = None,
                   *, path="legacy", printer=None) -> dict:
    """Собрать одну модель существующим путём и сложить четыре вида в out_dir/<id>/.

    requests_root — папка, относительно которой лежит request.reference (H.5, фото для fidelity).
    """
    reference_image = None
    if request.reference:
        with Workspace(requests_root or ".").open_file(request.reference, "rb") as stream:
            reference_image = stream.read()
    work_path = Path(work_dir) / request.id
    if path == "run2" and request.mode == "print":
        work, report = render_print_request(request, work_path, sandbox, stage, printer)
        observation = None
    elif path == "run2" and request.mode == "prop":
        data = prepare_prop(request.prompt, request.features, router, stage,
                            dimensions_mm=request.dimensions_mm, reference=reference_image)
        work, report = render_prop(work_path, sandbox, stage, data)
        observation = data["reference"]
    elif path == "kit":
        if request.mode != "character":
            raise ValueError("Конструктор собирает только персонажей")
        try:
            data = prepare_kit(request.prompt, request.features, reference_image, router, stage)
        except StructuredOutputError as error:
            if reference_image or router is None:
                raise
            data = prepare_kit(request.prompt, request.features, None, None, stage)
            data["interpreter_fallback"] = "Ответ о слотах отклонён: " + error.detail
        work, report = render_kit(work_path, sandbox, stage, data, reference_image)
        observation = data["reference"]
    else:
        spec, observation, model = build_asset_spec(request.prompt, list(request.features), None,
                                                   request.mode, router, stage)
        data = {"spec": spec.model_dump(), "prompt": request.prompt, "features": list(request.features),
                "provider": "blender-procedural", "interpreter": model, "reference": None,
                "reference_sha256": None, "views": list(VIEW_NAMES)}
        work, report = render_asset(work_path, sandbox, stage, data, reference_image)
    views = {}
    target = Path(out_dir) / request.id
    target.mkdir(parents=True, exist_ok=True)
    for name, filename in VIEWS:
        source = work.root / filename
        if not source.is_file():
            continue
        (target / f"{name}.png").write_bytes(source.read_bytes())
        views[name] = f"{request.id}/{name}.png"
    return {"views": views, "report": report, "observation": observation}
