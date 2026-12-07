"""Подбор слотов на хосте и запуск сборки персонажа в изолированном Blender."""

from __future__ import annotations

import hashlib
import json
import re
from io import BytesIO
from pathlib import Path

import httpx

from .cc0_body import body_origin, stage_cc0
from .character_sheet import PART_IDS, SPECIES_PRESETS, CharacterSheet, parse_sheet
from .fidelity import fidelity
from .part_forge import approved_parts
from .router import AgentOSError, StructuredOutputError
from .scene_asset import (
    ASSET_FILES,
    observe_reference,
    report_with_quality,
    structured_scene,
)
from .scene_coverage import (
    coverage,
    keyword_features,
    kit_requirements,
    requested_features,
)
from .scene_tools import ASSET_IMAGE, SceneTools
from .tools.base import ToolError
from .tools.sandbox import DockerExecutor
from .tools.workspace import Workspace

KIT_FILES = (*ASSET_FILES, "model.fbx", "back.png", "left.png", "face.png", "hands.png", "scene-manifest.json")
KIT_SCRIPTS = ("blender_asset.py", "character_body.py", "character_finish.py", "character_parts.py", "blender_quadruped.py", "blender_forge.py", "blender_cc0_body.py", "blender_cloth_checks.py", "blender_kit_style.py", "blender_unity_checks.py", "blender_character_clips.py")
PART_FEATURE = {
    "hair_short": "hair", "hair_long": "hair", "hair_bun": "hair", "hood": "hood", "cap": "cap",
    "tunic": "tunic", "jacket": "jacket", "chest_armor": "armor", "pauldron": "shoulder",
    "cloak_short": "cloak", "cloak_long": "cloak", "cloak_leaves": "leaves", "leaf_wreath": "wreath",
    "belt": "belt", "belt_pouch": "pouch", "shoulder_bag": "satchel", "backpack": "backpack",
    "hand_bag": "satchel", "trousers": "pants", "skirt": "skirt", "kilt": "skirt", "boots": "boots", "shoes": "shoes",
    "gloves": "gloves", "bracers": "bracers", "staff": "staff", "sword": "sword", "shield": "shield", "bow": "bow",
    "helmet": "helmet",
    "beard": "beard", "horns": "horns", "tail": "tail",
    "saddle": "saddle", "animal_armor": "animal_armor",
}
STYLE_RULES = {"low_poly": "low", "mid_poly": "mid"}


def select_slots(text, requested, sheet):
    """Сохранить явно названные части, стиль и позу при выборе слотов моделью."""
    keys = set(requested)
    for species in ("fox", "wolf", "cat", "horse"):
        if species in keys and not keys.intersection({"druid", "elf", "dwarf", "orc"}):
            sheet["creature"] = species
            sheet["creature_gear"] = ("saddle" if "saddle" in keys else
                                      "animal_armor" if "animal_armor" in keys else None)
            break

    def named(slot, key, identifier, **parameters):
        if key in keys:
            existing = sheet[slot] or {}
            sheet[slot] = (existing if existing.get("id") == identifier else {"id": identifier}) | parameters

    for key, style in STYLE_RULES.items():
        if key in keys:
            sheet["body"]["style"] = style
    sheet["pose"] = "T" if "t_pose" in keys else "idle" if "idle_pose" in keys else "A"
    if re.search(r"\bchibi\b|чиби", text):
        sheet["body"]["chibi"] = True
    for species in ("elf", "dwarf", "orc", "child", "chibi"):
        if species in keys or re.search({"child": r"\bchild\b|реб[её]нок|детск\w*",
                                        "chibi": r"\bchibi\b|чиби"}.get(species, r"(?!)"), text):
            sheet["body"].update(SPECIES_PRESETS[species], species=species)
            if species == "dwarf":
                keys.add("beard")
            break
    if re.search(r"\b(?:smile|smiling)\b|улыб\w*", text):
        sheet["body"]["expression"] = "smile"
    elif re.search(r"\bstern\b|суров\w*", text):
        sheet["body"]["expression"] = "stern"
    if re.search(r"\bfingers\b|пальц\w*", text):
        sheet["body"]["fingers"] = True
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
    named("headwear", "helmet", "helmet")
    named("headwear", "hood", "hood")
    named("torso", "tunic", "tunic")
    named("torso", "jacket", "jacket")
    named("torso", "armor", "chest_armor")
    if "leather" in keys and sheet["torso"]["id"] != "chest_armor":
        sheet["torso"]["material"] = "leather"
    if "cloak" in keys:
        short_cloak = r"\bshort(?:er)?\s+(?:cloak|cape|mantle)\b|коротк\w*\s+(?:плащ|накидк)|плащ\w*\s+коротк"
        length = "short" if re.search(short_cloak, text) else "long"
        named("cloak", "cloak", "cloak_" + length)
    if "leaves" in keys and sheet["cloak"]:
        sheet["cloak"]["leaves"] = True
    named("bag", "satchel", "shoulder_bag")
    if re.search(r"\bhandbag\b|сум\w* в рук\w*", text):
        sheet["bag"] = {"id": "hand_bag"}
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
    anatomy = {part["id"]: part for part in sheet["anatomy"]}
    for identifier in PART_IDS["anatomy"]:
        if PART_FEATURE[identifier] in keys:
            anatomy.setdefault(identifier, {"id": identifier})
    sheet["anatomy"] = list(anatomy.values())
    if re.search(r"\b(?:female|woman|feminine)\b|женщин\w*|женствен\w*", text):
        sheet["body"]["build"] = "feminine"
    if sheet["body"]["style"] == "mid":
        sheet["body"]["fingers"] = True
    if "druid" in keys and sheet["body"]["style"] == "mid" and re.search(r"\bchunky\b|массивн\w*", text):
        sheet["body"].update(chunky=True, head_scale=1.23, build="stocky", fingers=True, expression="stern")
        if not sheet["headwear"] and not sheet["hair"]:
            sheet["headwear"] = {"id": "hood", "color": "#4B5736"}
        if "shoes" not in keys:
            sheet["footwear"] = {"id": "boots", "color": "#4B3021"}
        if sheet["cloak"] and sheet["cloak"].get("leaves"):
            sheet["cloak"].update(leaf_size=1.25, color="#586B36")
        if sheet["bag"] and sheet["bag"]["id"] == "belt_pouch":
            sheet["bag"].update(scale=1.2, color="#B28348")
    if re.search(r"\b(?:no|without) weapons?\b|без оружия", text):
        sheet["accessories"] = [p for p in sheet["accessories"] if p["id"] not in {"staff", "bow", "sword"}]
    if re.search(r"\b(?:no|without) (?:a )?(?:cloak|cape)\b|без плаща", text):
        sheet["cloak"] = None
    return parse_sheet(sheet)


def edit_sheet(source, instruction):
    """Применить одну адресную правку к копии полной анкеты."""
    sheet = parse_sheet(source).model_dump()
    text = instruction.lower()
    if re.search(r"(плащ.*короче|укороти.*плащ|shorten.*cloak|shorter.*cloak)", text) and sheet["cloak"]:
        sheet["cloak"]["id"] = "cloak_short"
    elif re.search(r"(добавь.*шлем|add.*helmet)", text):
        sheet["headwear"] = {"id": "helmet"}
    elif re.search(r"(убери.*посох|remove.*staff)", text):
        sheet["accessories"] = [p for p in sheet["accessories"] if p["id"] != "staff"]
    elif re.search(r"выше|taller", text):
        sheet["body"]["height_m"] = min(3., round(sheet["body"]["height_m"] + .1, 3))
    elif re.search(r"улыб|smil", text):
        sheet["body"]["expression"] = "smile"
    else:
        raise ValueError("Не распознана правка анкеты или отсутствует нужная часть.")
    return parse_sheet(sheet).model_dump()


def prepare_kit(prompt, features, reference, router, stage, on_observation=None):
    """Модель предлагает анкету. При недоступности работают локальные правила."""
    observation = observe_reference(reference, router, stage, on_observation) if reference and router else None
    brief = prompt + "\n" + "\n".join(features)
    observed = ""
    if observation:
        observed = " ".join([observation.silhouette, *observation.clothing, *observation.accessories])
    stage("specify", 1)
    requested, negatives = kit_requirements(prompt, features, router)
    directives = keyword_features(brief)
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
    data["cc0_preset"] = None
    data["seed"] = int.from_bytes(hashlib.sha256(brief.encode()).digest()[:4], "big")
    if "white_background" in directives:
        data["white_background"] = True
    selected = select_slots((brief + "\n" + observed).casefold(),
                            [*requested, *directives, *requested_features(observed)], data)
    return {"provider": "blender-kit", "spec": selected.model_dump(), "prompt": prompt, "features": list(features),
            "negative_constraints": negatives, "requested_features": requested, "reference": observation.model_dump() if observation else None,
            "reference_sha256": hashlib.sha256(reference).hexdigest() if reference else None,
            "interpreter": interpreter, "interpreter_fallback": fallback}


def kit_evidence(report):
    spec = report["spec"]
    parts = [row for row in report["parts"] if row["triangles"]]
    evidence = {PART_FEATURE.get(row["id"], row.get("feature", row["id"])): ("built", row["id"]) for row in parts}
    evidence["full_body"] = ("built", "body")
    if spec.get("creature"):
        evidence.update({spec["creature"]: ("built", "quadruped"), "tail": ("built", "quadruped")})
    species = spec["body"].get("species")
    if species in {"elf", "dwarf", "orc"}:
        evidence[species] = ("built", "preset_" + species)
    evidence["unified_mesh"] = ("approximated", "body") if report["body"]["shells"] == 1 else ("missing", None)
    if not spec.get("creature"):
        evidence[{"A": "a_pose", "T": "t_pose", "idle": "idle_pose"}[spec["pose"]]] = ("built", "body")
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


def render_kit(work, sandbox, stage, data, reference_image=None, *, cc0_body_dir=None):
    ws = Workspace(work)
    source = Path(__file__).parent
    for script in KIT_SCRIPTS:
        with ws.open_file(script, "w") as stream:
            stream.write((source / script).read_text(encoding="utf-8"))
    if preset := data["spec"].get("cc0_preset"):
        if data["spec"]["pose"] != "A" or data["spec"].get("creature"):
            raise ToolError("Источник MakeHuman поддерживает только исходную A-позу гуманоида.")
        stage_cc0(ws, preset, cc0_body_dir)
    generated = approved_parts(data["prompt"], data.get("features", ())) if not data["spec"].get("creature") else []
    if generated:
        data = data | {"generated_parts": generated, "requested_features": list(dict.fromkeys(
            data["requested_features"] + [row["prompt"] for row in generated]))}
    with ws.open_file("spec.json", "w") as stream:
        json.dump(data, stream, ensure_ascii=False)
    stage("render", 1)
    scene = SceneTools(ws, DockerExecutor(ws, ASSET_IMAGE, sandbox.memory, sandbox.cpus, False))
    scene.render_asset((source / "blender_kit.py").read_text(encoding="utf-8"))
    stage("geometry", 1)
    with ws.open_file("scene-report.json", "r") as stream:
        report = report_with_quality(json.load(stream))
    report["coverage"] = coverage(data["requested_features"], kit_evidence(report))
    if not data["spec"].get("creature"):
        report["body_origin"] = body_origin(preset)
    with ws.open_file("scene-manifest.json", "w") as stream:
        json.dump({"files": KIT_FILES, "body_origin": report.get("body_origin")}, stream, ensure_ascii=False)
    report["negative_constraints"] = data.get("negative_constraints", [])
    report["model_properties"] = {"unified_mesh": {"scope": "body_with_parts",
        "passed": report["body"]["shells"] == 1 and report["body"]["watertight"]
        and report["validity"]["checks"]["part_budgets"]}}
    report["render_conditions"] = {"white_background": {"scope": "preview",
        "passed": data["spec"]["white_background"]}}
    if reference_image:
        report["fidelity"] = fidelity(ws.resolve("front.png"), BytesIO(reference_image))
    with ws.open_file("scene-report.json", "w") as stream:
        json.dump(report, stream, ensure_ascii=False)
    return ws, report
