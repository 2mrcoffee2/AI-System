"""Запрошенные признаки и свидетельства из построенной сцены."""

from __future__ import annotations

import re
from typing import Annotated, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from ...core.router import AgentOSError

# Порядок задаёт стабильное отображение в отчёте. Неизвестные признаки
# тоже сохраняются, когда их вернула модель или передали явным списком.
FEATURE_RULES = {
    "fox": ("лиса", r"\bfox(?:es)?\b|\bлис(?:а|ы|у|ичка)\b"),
    "wolf": ("волк", r"\b(?:wolf|wolves)\b|волк\w*"),
    "cat": ("кошка", r"\bcat(?:s)?\b|кот\b|кошк\w*"),
    "horse": ("лошадь", r"\bhorse(?:s)?\b|лошад\w*|конь\b"),
    "saddle": ("седло", r"\bsaddles?\b|седл\w*"),
    "animal_armor": ("бронежилет", r"\b(?:barding|animal armor)\b|бронежилет\w*"),
    "elf": ("эльф", r"\b(?:elf|elves|elven)\b|эльф\w*"),
    "dwarf": ("гном", r"\b(?:dwarf|dwarves)\b|гном\w*"),
    "orc": ("орк", r"\borcs?\b|\bорк\w*"),
    "beard": ("борода", r"\bbeards?\b|бород\w*"),
    "horns": ("рога", r"\bhorns?\b|рог(?:а|ов|ом|ами)\b"),
    "tail": ("хвост", r"\btails?\b|хвост\w*"),
    "druid": ("друид", r"\bdruids?\b|друид\w*"),
    "cloak": ("плащ", r"\b(?:cloak|cape|mantle)s?\b|плащ\w*|накидк\w*"),
    "leaves": ("листья", r"\b(?:leafy|leaves|leaf|foliage)\b|листь\w*|листов?\w*"),
    "tunic": ("туника", r"\btunics?\b|туник\w*"),
    "jacket": ("куртка", r"\b(?:jacket|coat)s?\b|куртк\w*"),
    "armor": ("броня", r"\b(?:armou?r|breastplate|chestplate)\b|брон[яеи]\w*|нагрудник\w*"),
    "hood": ("капюшон", r"\bhood(?:ed)?\b|капюшон\w*"),
    "cap": ("шапка", r"\b(?:hat|cap|beanie)s?\b|шапк\w*"),
    "helmet": ("шлем", r"\bhelmets?\b|шлем\w*"),
    "hair": ("волосы", r"\b(?:hair|haircut|topknot|hair bun)\b|волос\w*|прич[её]ск\w*"),
    "pouch": ("поясная сумка", r"\b(?:pouch(?:es)?|belt bag|(?:belt|waist) satchel)\b|поясн\w* сум\w*|сум\w* на пояс\w*"),
    "satchel": ("сумка", r"\b(?:satchel|shoulder bag|handbag|bag)s?\b|сум(?:ка|ку|кой|ки|ок)\b"),
    "belt": ("пояс", r"\bbelts?\b|пояс\w*|ремень\b"),
    "boots": ("сапоги", r"\bboots?\b|сапог\w*"),
    "shoes": ("ботинки", r"\bshoes?\b|ботин\w*|туфл\w*"),
    "gloves": ("перчатки", r"\bgloves?\b|перчат\w*"),
    "bracers": ("наручи", r"\bbracers?\b|наруч\w*"),
    "pants": ("штаны", r"\b(?:pants|trousers|leggings)\b|брюк\w*|штан\w*"),
    "skirt": ("юбка или килт", r"\b(?:skirt|kilt)s?\b|юбк\w*|килт\w*"),
    "shoulder": ("наплечник", r"\b(?:pauldron|shoulder plate)s?\b|наплечник\w*"),
    "backpack": ("рюкзак", r"\b(?:backpack|rucksack)s?\b|рюкзак\w*"),
    "staff": ("посох", r"\b(?:staff|stave)s?\b|посох\w*"),
    "sword": ("меч", r"\bswords?\b|\bмеч\w*"),
    "shield": ("щит", r"\bshields?\b|\bщит\w*"),
    "bow": ("лук", r"\b(?:bow|longbow|shortbow)s?\b|\bлук\w*"),
    "wreath": ("венок", r"\b(?:wreath|leaf crown)s?\b|вен(?:ок|к\w*)"),
    "visor": ("забрало", r"\bvisors?\b|забрал\w*"),
    "idle_pose": ("расслабленная поза", r"\bidle(?: pose)?\b|расслаблен\w* поз\w*"),
    "a_pose": ("A-поза", r"\b[aа][-_ ](?:pose|поз\w*)\b|\bпоз\w*\s+[aа]\b"),
    "t_pose": ("T-поза", r"\b[tт][-_ ](?:pose|поз\w*)\b|\bпоз\w*\s+[tт]\b"),
    "low_poly": ("low-poly", r"\blow[-_ ]poly\b|низкополигональн\w*"),
    "mid_poly": ("mid-poly", r"\bmid[-_ ]poly\b|среднеполигональн\w*"),
    "white_background": ("белый фон", r"\bwhite background\b|бел\w* фон\w*"),
    "full_body": ("в полный рост", r"\bfull[- ]body\b|в полный рост"),
    "unified_mesh": ("единая сетка", r"\b(?:unified|continuous|single|seamless) mesh\b|един\w* сетк\w*"),
    "leather": ("кожа", r"\bleather\b|кожан\w*"),
    "trunk": ("ствол", r"\btrunks?\b|ствол\w*"),
    "roots": ("корни", r"\broots?\b|корн\w*"),
    "canopy": ("крона", r"\b(?:canopy|foliage clusters|tree crown)\b|крон\w*"),
    "handle": ("ручка", r"\bhandles?\b|руч(?:к|ек)\w*"),
    "panels": ("панели", r"\b(?:glazed )?panels\b|панел\w*"),
    "candle": ("свеча", r"\bcandles?\b|свеч\w*"),
    "braces": ("рейки", r"\b(?:cross braces|crossed slats)\b|ре[йе]к\w*"),
    "hoops": ("обручи", r"\bhoops?\b|обруч\w*"),
    "bung": ("пробка", r"\b(?:bung|stopper)\b|пробк\w*"),
    "base_flat": ("плоское основание", r"\bflat (?:base|bottom)\b|плоск\w* основан\w*"),
    "lid": ("крышка", r"\blids?\b|крышк\w*"),
    "hinges": ("петли", r"\bhinges?\b|петл\w*"),
    "winch": ("ворот", r"\bwinch\b|ворот\w*"),
    "bucket": ("ведро", r"\bbucket\b|ведр\w*"),
    "cover": ("навес", r"\b(?:roof|awning)\b|навес\w*"),
}

FeatureName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Status = Literal["built", "approximated", "missing"]


class FeatureMention(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feature: FeatureName
    quote: FeatureName


class FeatureRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    features: list[FeatureMention] = Field(max_length=24)


def affirmed(text, start):
    clause = re.split(r"[,.;\n]|\b(?:and|with|but|и|с|но)\b", text[:start], flags=re.IGNORECASE)[-1]
    return not re.search(r"\b(?:no|without|exclude|без|никаких)\b", clause, re.IGNORECASE)


def keyword_features(text: str) -> list[str]:
    """Двуязычные правила для работы без модели."""
    result = []
    for feature, (_, pattern) in FEATURE_RULES.items():
        for match in re.finditer(pattern, text, re.IGNORECASE):
            if affirmed(text, match.start()):
                result.append(feature)
                break
    if "pouch" in result and "satchel" in result and not re.search(r"shoulder bag|сум\w* через плечо", text, re.IGNORECASE):
        result.remove("satchel")
    return result


def normalize_feature(label):
    key = label.strip().casefold()
    if key in FEATURE_RULES:
        return [key]
    return keyword_features(key.replace("_", " ")) or [label.strip()]


def requested_features(prompt: str, features=(), router=None) -> list[str]:
    explicit = [feature for text in features for feature in normalize_feature(text)]
    requested = keyword_features(prompt) + explicit
    role = next((name for name in ("small", "fast") if router is not None and name in router.cfg.roles), None)
    if role is not None:
        brief = "\n".join((prompt, *features))
        messages = [
            {"role": "system", "content": (
                "Extract explicitly requested visible geometry, materials, pose and style from the brief. "
                "Exclude negated details, camera instructions (except full body/background), and implied traits. "
                "For each item give a short feature label in the input language and quote the shortest exact "
                "phrase from the brief that requests it. Skip terms like 3D model or game character. "
                "Do not duplicate details. Return an empty list if none are requested."
            )},
            {"role": "user", "content": brief},
        ]
        try:
            parsed = router.chat(role, messages, schema=FeatureRequest, think=False, num_predict=360,
                                 max_retries=0, keep_alive=0).parsed
        except (AgentOSError, OSError, httpx.HTTPError):
            parsed = None
        if isinstance(parsed, FeatureRequest):
            text = brief.casefold()
            for item in parsed.features:
                quote = item.quote.casefold()
                if not any(affirmed(text, m.start()) for m in re.finditer(re.escape(quote), text)):
                    continue
                if not affirmed(quote, len(quote)):
                    continue
                direct = keyword_features(quote)
                labels = normalize_feature(item.feature)
                requested.extend(label for label in labels if not direct or label in direct)
    return list(dict.fromkeys(feature for feature in requested if feature))


KIT_RENDER_TERMS = frozenset({
    "stylized", "style", "chunky", "smooth", "simple", "game", "character",
    "full_body", "isolated", "plain", "white_background", "mid_poly", "low_poly", "unified_mesh", "body",
})
NEGATIVE_CLAUSE = re.compile(r"\b(?:no|without|exclude|без|никаких)\s+([^,.;\n]+)", re.IGNORECASE)


def kit_requirements(prompt, features=(), router=None):
    brief = "\n".join((prompt, *features))
    negatives = [match[1].strip() for match in NEGATIVE_CLAUSE.finditer(brief)]
    selected = requested_features(prompt, features, router)
    required = [label for label in selected
                if label.casefold().replace("-", "_").replace(" ", "_") not in KIT_RENDER_TERMS
                and not any(re.search(r"\b" + re.escape(label) + r"\b", n, re.IGNORECASE) for n in negatives)]
    return required, negatives


def coverage(requested, evidence: dict[str, tuple[Status, str]]) -> list[dict]:
    rows = []
    for feature in requested:
        label = FEATURE_RULES.get(feature, (feature, ""))[0]
        status, part = evidence.get(feature, ("missing", ""))
        reason = {"built": "Построенная часть: " + part if part else "Признак подтверждён отчётом",
                  "approximated": "Приближение частью: " + part if part else "Геометрическое приближение",
                  "missing": "В отчёте сборки нет соответствующей части"}[status]
        rows.append({"id": feature, "feature": label, "status": status, "part": part or None, "reason": reason})
    return rows


def legacy_evidence(spec: dict) -> dict[str, tuple[Status, str]]:
    parts = {feature: ("built", feature) for feature in (
        "full_body", "a_pose", "t_pose", "low_poly", "white_background") if (
        spec.get("pose") == feature or spec.get("style") == feature or spec.get(feature)
        or feature == "full_body" and spec.get("kind") in {"humanoid", "robot", "quadruped"}
    )}
    if spec.get("kind") != "humanoid":
        return parts
    for feature in ("boots", "backpack", "visor", "satchel", "shoulder"):
        if spec.get(feature) not in {None, False, "none"}:
            parts[feature] = ("built", feature)
    if spec.get("satchel"):
        parts["pouch"] = ("approximated", "satchel")
    outfit = spec.get("outfit")
    if outfit in {"jacket", "armor"}:
        parts[outfit] = ("built", outfit)
    if outfit in {"plain", "jacket", "overalls"}:
        parts["tunic"] = ("approximated", "торс шаблона")
    if spec.get("outfit") == "overalls":
        parts["pants"] = ("approximated", "комбинезон")
    if not spec.get("boots"):
        parts["shoes"] = ("approximated", "обувь шаблона")
    return parts
