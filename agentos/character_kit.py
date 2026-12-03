"""Подбор слотов на хосте и запуск сборки персонажа в изолированном Blender."""

from __future__ import annotations

import hashlib
import json
import re
from io import BytesIO
from pathlib import Path

import httpx

from .character_sheet import PART_IDS, CharacterSheet, parse_sheet
from .fidelity import fidelity
from .router import AgentOSError, StructuredOutputError
from .scene_asset import (
    ASSET_FILES,
    observe_reference,
    report_with_quality,
    structured_scene,
)
from .scene_coverage import coverage, requested_features
from .scene_tools import ASSET_IMAGE, SceneTools
from .tools.sandbox import DockerExecutor
from .tools.workspace import Workspace

KIT_FILES = (*ASSET_FILES, "model.fbx", "back.png")
KIT_SCRIPTS = ("blender_asset.py", "character_body.py", "character_finish.py", "character_parts.py")
PART_FEATURE = {
    "hair_short": "hair", "hair_long": "hair", "hair_bun": "hair", "hood": "hood", "cap": "cap",
    "tunic": "tunic", "jacket": "jacket", "chest_armor": "armor", "pauldron": "shoulder",
    "cloak_short": "cloak", "cloak_long": "cloak", "cloak_leaves": "leaves", "leaf_wreath": "wreath",
    "belt": "belt", "belt_pouch": "pouch", "shoulder_bag": "satchel", "backpack": "backpack",
    "trousers": "pants", "skirt": "skirt", "kilt": "skirt", "boots": "boots", "shoes": "shoes",
    "gloves": "gloves", "bracers": "bracers", "staff": "staff", "sword": "sword", "shield": "shield", "bow": "bow",
}
STYLE_RULES = {"low_poly": "low", "mid_poly": "mid"}


def select_slots(text, requested, sheet):
    """Сохранить явно названные части, стиль и позу при выборе слотов моделью."""
    keys = set(requested)

    def named(slot, key, identifier, **parameters):
        if key in keys:
            existing = sheet[slot] or {}
            sheet[slot] = (existing if existing.get("id") == identifier else {"id": identifier}) | parameters

    for key, style in STYLE_RULES.items():
        if key in keys:
            sheet["body"]["style"] = style
    for key in ("a_pose", "t_pose"):
        if key in keys:
            sheet["pose"] = key[0].upper()
    if re.search(r"\bchibi\b|чиби", text):
        sheet["body"]["chibi"] = True
    for build, words in (("slim", r"\b(?:slim|slender)\b|строй\w*"),
                         ("stocky", r"\b(?:stocky|broad)\b|коренаст\w*")):
        if re.search(words, text):
            sheet["body"]["build"] = build
    if match := re.search(r"\b(\d(?:[.,]\d+)?)\s*(?:m|м)(?!\w)|\b(\d{2,3})\s*(?:cm|см)\b", text):
        height = float(match[1].replace(",", ".")) if match[1] else int(match[2]) / 100
        if .45 <= height <= 3.0:
            sheet["body"]["height_m"] = height
    named("hair", "hair", "hair_bun" if re.search(r"\bbun\b|пучок", text) else
          "hair_long" if re.search(r"\blong hair\b|длинн\w* волос", text) else "hair_short")
    named("headwear", "cap", "cap")
    named("headwear", "hood", "hood")
    named("torso", "tunic", "tunic")
    named("torso", "jacket", "jacket")
    named("torso", "armor", "chest_armor")
    if "leather" in keys and sheet["torso"]["id"] != "chest_armor":
        sheet["torso"]["material"] = "leather"
    if "cloak" in keys:
        length = "short" if re.search(r"\bshort\b|коротк\w*", text) else "long"
        named("cloak", "cloak", "cloak_" + length)
    if "leaves" in keys and sheet["cloak"]:
        sheet["cloak"]["leaves"] = True
    named("bag", "satchel", "shoulder_bag")
    named("bag", "pouch", "belt_pouch")
    if "pouch" in keys or "belt" in keys:
        sheet["belt"] = sheet["belt"] or {"id": "belt"}
    if "backpack" in keys and not sheet["bag"]:
        named("bag", "backpack", "backpack")
    named("legs", "pants", "trousers")
    named("legs", "skirt", "kilt" if re.search(r"\bkilt\b|килт", text) else "skirt")
    named("footwear", "shoes", "shoes")
    named("footwear", "boots", "boots")
    named("hands", "gloves", "gloves")
    named("hands", "bracers", "bracers")
    accessories = {part["id"]: part for part in sheet["accessories"]}
    needed = [(k, PART_FEATURE[k]) for k in PART_IDS["accessories"] if PART_FEATURE[k] in keys]
    for identifier, feature in needed:
        if feature == "backpack" and (sheet["bag"] or {}).get("id") == identifier:
            continue
        if feature == "wreath" and not sheet["headwear"]:
            sheet["headwear"] = accessories.pop(identifier, {"id": identifier})
        else:
            accessories.setdefault(identifier, {"id": identifier})
    sheet["accessories"] = list(accessories.values())[:4]
    return parse_sheet(sheet)


def prepare_kit(prompt, features, reference, router, stage, on_observation=None):
    """Модель предлагает анкету. При недоступности работают локальные правила."""
    observation = observe_reference(reference, router, stage, on_observation) if reference and router else None
    brief = prompt + "\n" + "\n".join(features)
    observed = ""
    if observation:
        observed = " ".join([observation.silhouette, *observation.clothing, *observation.accessories])
    stage("specify", 1)
    requested = requested_features(brief, features, router)
    sheet = CharacterSheet(name=prompt.split(",")[0].strip()[:100] or "Персонаж",
                           footwear={"id": "shoes"})
    interpreter = "rules"
    fallback = None
    if router is not None and "fast" in router.cfg.roles:
        messages = [
            {"role": "system", "content": (
                "Produce a CharacterSheet v2 JSON object for a stylized humanoid. "
                "Only use requested parts or defaults, omit unused slots. IDs per slot: "
                + json.dumps(PART_IDS) + ". Every populated slot is an object like "
                '{"id":"tunic","material":"leather","color":"#503B26"}. '
                "Do not invent fields or identifiers. A/T are the supported poses. Use low/mid for style."
            )},
            {"role": "user", "content": brief + ("\nReference visible details: " + observed if observed else "")},
        ]
        try:
            sheet = structured_scene(router, "fast", messages, CharacterSheet, stage, "specify")
            interpreter = router.role("fast").model
        except StructuredOutputError as error:
            if "Неизвестная часть" in error.detail:
                raise
            if "value_error" in error.detail:
                error.detail += ". Допустимые части по слотам: " + "; ".join(
                    f"{slot}: {', '.join(ids)}" for slot, ids in PART_IDS.items())
                raise
            fallback = "Ответ малой модели не прошёл проверку CharacterSheet v2."
        except (AgentOSError, OSError, httpx.HTTPError):
            fallback = "Локальная модель недоступна."
    data = sheet.model_dump()
    data["seed"] = int.from_bytes(hashlib.sha256(brief.encode()).digest()[:4], "big")
    if "white_background" in requested:
        data["white_background"] = True
    selected = select_slots((brief + "\n" + observed).casefold(),
                            [*requested, *requested_features(observed)], data)
    return {"provider": "blender-kit", "spec": selected.model_dump(), "prompt": prompt, "features": list(features),
            "requested_features": requested, "reference": observation.model_dump() if observation else None,
            "reference_sha256": hashlib.sha256(reference).hexdigest() if reference else None,
            "interpreter": interpreter, "interpreter_fallback": fallback}


def kit_evidence(report):
    spec = report["spec"]
    parts = [row for row in report["parts"] if row["triangles"]]
    evidence = {PART_FEATURE[row["id"]]: ("built", row["id"]) for row in parts}
    evidence["full_body"] = ("built", "body")
    evidence["unified_mesh"] = ("approximated", "body") if report["body"]["shells"] == 1 else ("missing", None)
    evidence["a_pose" if spec["pose"] == "A" else "t_pose"] = ("built", "body")
    evidence[spec["body"]["style"] + "_poly"] = ("built", "body")
    if spec["white_background"]:
        evidence["white_background"] = ("built", "studio")
    if any(row["material"].startswith("leather ") for row in parts):
        evidence["leather"] = ("built", next(row["id"] for row in parts if row["material"].startswith("leather ")))
    if {"cloak", "leaves", "tunic"} <= evidence.keys():
        evidence["druid"] = ("approximated", "cloak_leaves + tunic")
    if "wreath" in evidence:
        evidence.setdefault("leaves", ("built", "leaf_wreath"))
    return evidence


def render_kit(work, sandbox, stage, data, reference_image=None):
    ws = Workspace(work)
    source = Path(__file__).parent
    for script in KIT_SCRIPTS:
        with ws.open_file(script, "w") as stream:
            stream.write((source / script).read_text(encoding="utf-8"))
    with ws.open_file("spec.json", "w") as stream:
        json.dump(data, stream, ensure_ascii=False)
    stage("render", 1)
    scene = SceneTools(ws, DockerExecutor(ws, ASSET_IMAGE, sandbox.memory, sandbox.cpus, False))
    scene.render_asset((source / "blender_kit.py").read_text(encoding="utf-8"))
    stage("geometry", 1)
    with ws.open_file("scene-report.json", "r") as stream:
        report = report_with_quality(json.load(stream))
    report["coverage"] = coverage(data["requested_features"], kit_evidence(report))
    if reference_image:
        report["fidelity"] = fidelity(ws.resolve("front.png"), BytesIO(reference_image))
    with ws.open_file("scene-report.json", "w") as stream:
        json.dump(report, stream, ensure_ascii=False)
    return ws, report
