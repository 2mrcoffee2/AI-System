"""Анкета игрового предмета. Категория выбирается по исходному тексту."""

import hashlib
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .scene_coverage import affirmed

PROP_WORDS = {
    "bow": r"\bbows?\b|\bлук\w*", "dagger": r"\bdaggers?\b|кинжал",
    "torch": r"\btorch(?:es)?\b|факел", "bed": r"\bbeds?\b|кроват",
    "shelf": r"\b(?:shelf|shelves)\b|полк[аиу]", "stump": r"\bstumps?\b|пень|пн[яи]",
    "tower": r"\btowers?\b|башн", "gate": r"\bgates?\b|ворота",
    "tree": r"\b(?:trees?|oaks?|pine tree|birch)\b|дерев(?!янн)|дуб|сосн|бер[её]з",
    "bush": r"\b(?:bush(?:es)?|shrub)s?\b|куст\w*",
    "rock": r"\b(?:rock|boulder)s?\b|скал|камень|камн|валун",
    "mushroom": r"\bmushrooms?\b|гриб",
    "crystal": r"\bcrystals?\b|кристалл",
    "crate": r"\bcrates?\b|ящик",
    "barrel": r"\bbarrels?\b|бочк",
    "chest": r"\b(?:chest|trunk box)\b|сундук",
    "sword": r"\bswords?\b|\bмеч\w*",
    "axe": r"\baxe[s]?\b|топор",
    "shield": r"\bshields?\b|\bщит\w*",
    "staff": r"\b(?:staff|stave)\b|посох",
    "potion": r"\bpotions?\b|зель[ея]|флакон",
    "lantern": r"\b(?:lantern|lamp)s?\b|фонар[ьи]|ламп",
    "table": r"\btables?\b|\bстол(?:а|ом|ы)?\b",
    "chair": r"\bchairs?\b|стул",
    "stool": r"\bstools?\b|табурет",
    "fence": r"\bfences?\b|забор|изгород",
    "well": r"\b(?:water |stone )?well\b|колодец|колодц",
    "campfire": r"\b(?:campfire|bonfire)s?\b|кост[её]р|костр",
    "house": r"\b(?:house|cabin|hut)s?\b|\bдом(?:ик|а|ом)?\b|хижин",
    "sign": r"\b(?:road.sign|signpost|signboard)s?\b|указател",
    "cart": r"\b(?:cart|wagon)s?\b|телег|тележк",
}
PropKind = Literal[
    "bow", "dagger", "torch", "bed", "shelf", "stump", "tower", "gate",
    "tree",
    "bush",
    "rock",
    "mushroom",
    "crystal",
    "crate",
    "barrel",
    "chest",
    "sword",
    "axe",
    "shield",
    "staff",
    "potion",
    "lantern",
    "table",
    "chair",
    "stool",
    "fence",
    "well",
    "campfire",
    "house",
    "sign",
    "cart",
]
Preset = Literal["unity", "unreal", "godot"]
Measure = float


class PropParameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    width_m: Measure = Field(default=1.0, ge=0.015, le=50)
    depth_m: Measure = Field(default=1.0, ge=0.015, le=50)
    height_m: Measure = Field(default=1.0, ge=0.015, le=50)
    count: int = Field(default=1, ge=1, le=8)
    seed: int = Field(default=0, ge=0, le=2**32 - 1)
    style: Literal["low", "mid"] = "low"
    rock_shape: Literal["cluster", "spire", "slab"] = "cluster"
    variant: Literal["oak", "pine", "birch"] = "oak"


class PropSheet(PropParameters):
    kind: PropKind
    preset: Preset = "godot"


SIZES = {
    "bow": (.38, .06, 1.35), "dagger": (.13, .035, .39), "torch": (.15, .15, .8),
    "bed": (1., 2., .5), "shelf": (1., .35, 1.4), "stump": (.8, .75, .62),
    "tower": (3.4, 3.4, 6.), "gate": (2.6, .4, 1.75),
    "tree": (4, 4, 5),
    "bush": (1.4, 1.1, 0.8),
    "rock": (1.25, 0.97, 0.65),
    "mushroom": (0.58, 0.54, 0.75),
    "crystal": (0.65, 0.55, 1),
    "crate": (0.85, 0.72, 0.75),
    "barrel": (0.72, 0.72, 0.95),
    "chest": (1.05, 0.59, 0.72),
    "sword": (0.31, 0.07, 1.18),
    "axe": (0.37, 0.12, 0.91),
    "shield": (0.65, 0.19, 0.82),
    "staff": (0.23, 0.19, 1.64),
    "potion": (0.22, 0.22, 0.34),
    "lantern": (0.31, 0.31, 0.63),
    "table": (1.5, 0.82, 0.76),
    "chair": (0.48, 0.51, 0.92),
    "stool": (0.48, 0.51, 0.48),
    "fence": (2, 0.19, 1.03),
    "well": (1.5, 1.4, 2.4),
    "campfire": (1.07, 1, 0.58),
    "house": (3.9, 3.3, 4),
    "sign": (0.92, 0.22, 1.75),
    "cart": (2, 1.37, 1.12),
}


def prop_kind(text: str) -> PropKind | None:
    hits = [
        (match.start(), kind)
        for kind, pattern in PROP_WORDS.items()
        for match in re.finditer(pattern, text, re.IGNORECASE)
        if affirmed(text[: match.start()], match.start())
    ]
    return min(hits)[1] if hits else None


def rule_parameters(kind, prompt, dimensions_mm=None):
    width, depth, height = SIZES[kind]
    text = prompt.casefold()
    if dimensions_mm:
        width, depth, height = (value / 1000 for value in dimensions_mm)
    elif match := re.search(
        r"(?:height|tall|высот\w*)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*(m|м)\b", text
    ):
        requested = float(match[1].replace(",", "."))
        if 0.015 <= requested <= 50:
            width, depth, height = (
                width * requested / height,
                depth * requested / height,
                requested,
            )
    match = re.search(r"\b([1-8])\s+(?:copies|instances|экземпляр\w*|штук\w*)\b", text)
    return PropParameters(
        width_m=width,
        depth_m=depth,
        height_m=height,
        count=int(match[1]) if match else 1,
        seed=int.from_bytes(hashlib.sha256(prompt.encode()).digest()[:4], "big"),
        style="mid" if re.search(r"mid[- ]poly|среднеполигон", text) else "low",
        rock_shape="spire" if re.search(r"spire|пик|шпиль", text) else
                  "slab" if re.search(r"slab|плит", text) else "cluster",
        variant="pine"
        if re.search(r"\bpine\b|сосн", text)
        else "birch"
        if re.search(r"\bbirch\b|бер[её]з", text)
        else "oak",
    )
