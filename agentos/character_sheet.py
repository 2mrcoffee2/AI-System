"""Слоты модульного гуманоидного персонажа и проверка входных данных."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    create_model,
    field_validator,
    model_validator,
)

Color = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
Style = Literal["low", "mid"]
Surface = Literal["cloth", "leather", "metal", "wood", "foliage"]
PART_IDS = {
    "hair": ("hair_short", "hair_long", "hair_bun"),
    "headwear": ("hood", "cap", "leaf_wreath", "helmet"),
    "torso": ("tunic", "jacket", "chest_armor"),
    "cloak": ("cloak_short", "cloak_long"),
    "belt": ("belt",),
    "bag": ("belt_pouch", "shoulder_bag", "backpack", "hand_bag"),
    "legs": ("trousers", "skirt", "kilt"),
    "footwear": ("boots", "shoes"),
    "hands": ("gloves", "bracers"),
    "accessories": ("pauldron", "staff", "sword", "shield", "bow", "leaf_wreath", "backpack"),
    "anatomy": ("beard", "horns", "tail"),
}


class SlotModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


SPECIES_PRESETS = {
    "elf": {"height_m": 1.88, "build": "slim"},
    "dwarf": {"height_m": 1.30, "build": "stocky"},
    "orc": {"height_m": 2.05, "build": "heavy", "skin": "#677D49"},
    "child": {"height_m": 1.10, "build": "slim", "chibi": True},
    "chibi": {"height_m": .95, "chibi": True},
}


class Body(SlotModel):
    species: Literal["human", "elf", "dwarf", "orc", "child", "chibi"] = "human"
    expression: Literal["neutral", "smile", "stern"] = "neutral"
    fingers: bool = False
    finger_rig: bool = False
    chunky: bool = False
    height_m: float = Field(default=1.75, ge=0.45, le=3.0)
    build: Literal["slim", "balanced", "stocky", "heavy", "tall", "feminine"] = "balanced"
    head_scale: float = Field(default=1, ge=0.88, le=1.23)
    limb_scale: float = Field(default=1, ge=0.83, le=1.17)
    style: Style = "low"
    chibi: bool = False
    skin: Color = "#BA8267"
    eyes: Color = "#352A25"


    @field_validator("skin", "eyes", mode="before")
    @classmethod
    def named_color(cls, value, info):
        swatches = {"skin": {"fair": "#E6BA9F", "tan": "#BA8267", "deep": "#694532"},
                    "eyes": {"brown": "#55382B", "blue": "#5189AF", "green": "#59845B"}}
        return swatches[info.field_name].get(value, value) if isinstance(value, str) else value

    @model_validator(mode="before")
    @classmethod
    def defaults_for_species(cls, value):
        if isinstance(value, dict) and isinstance(value.get("species"), str):
            return SPECIES_PRESETS.get(value["species"], {}) | value
        return value


class Part(SlotModel):
    id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
    color: Color | None = None
    material: Surface | None = None
    scale: float = Field(default=1, ge=0.8, le=1.2)


class Cloak(Part):
    leaves: bool = False
    leaf_count: int = Field(default=44, ge=6, le=90)
    leaf_size: float = Field(default=1, ge=0.6, le=1.5)
    leaf_color: Color = "#718848"


def slot_part(slot, base=Part):
    """Передать модели отдельное перечисление допустимых ID для каждого слота."""
    return create_model(
        slot.title() + "Part", __base__=base,
        id=(Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)],
            Field(json_schema_extra={"enum": list(PART_IDS[slot])})),
    )


class Hair(Part):
    @field_validator("color", mode="before")
    @classmethod
    def named_color(cls, value):
        colors = {"auburn": "#854329", "blond": "#D8BC83", "black": "#282423"}
        return colors.get(value, value) if isinstance(value, str) else value


HairPart = slot_part("hair", Hair)
HeadwearPart = slot_part("headwear")
TorsoPart = slot_part("torso")
CloakPart = slot_part("cloak", Cloak)
BeltPart = slot_part("belt")
BagPart = slot_part("bag")
LegsPart = slot_part("legs")
FootwearPart = slot_part("footwear")
HandsPart = slot_part("hands")
AccessoryPart = slot_part("accessories")
AnatomyPart = slot_part("anatomy")


class CharacterSheet(SlotModel):
    """Версия 2. Каждый слот принимает идентификаторы из каталога."""

    version: Literal[2] = 2
    cc0_preset: Literal["male", "female", "child"] | None = None
    creature: Literal["fox", "wolf", "cat", "horse"] | None = None
    creature_gear: Literal["saddle", "animal_armor"] | None = None
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)] = "Персонаж"
    body: Body = Field(default_factory=Body)
    pose: Literal["A", "T", "idle"] = "A"
    hair: HairPart | None = None
    headwear: HeadwearPart | None = None
    torso: TorsoPart = Field(default_factory=lambda: TorsoPart(id="tunic"))
    cloak: CloakPart | None = None
    belt: BeltPart | None = None
    bag: BagPart | None = None
    legs: LegsPart = Field(default_factory=lambda: LegsPart(id="trousers"))
    footwear: FootwearPart | None = None
    hands: HandsPart | None = None
    accessories: list[AccessoryPart] = Field(default_factory=list, max_length=4)
    anatomy: list[AnatomyPart] = Field(default_factory=list, max_length=3)
    seed: int = Field(default=0, ge=0, le=2**32 - 1)
    white_background: bool = True

    @field_validator(*PART_IDS)
    @classmethod
    def check_slot(cls, value, info):
        parts = value if isinstance(value, list) else [value] if value is not None else []
        valid = PART_IDS[info.field_name]
        identifiers = [part.id for part in parts]
        for identifier in identifiers:
            if identifier not in valid:
                raise ValueError(f"Неизвестная часть «{identifier}». Допустимые части: {', '.join(valid)}")
        if len(identifiers) != len(set(identifiers)):
            raise ValueError("Часть указана несколько раз")
        return value

    @field_validator("pose", mode="before")
    @classmethod
    def normalize_pose(cls, value):
        if isinstance(value, str):
            clean = value.strip().upper().replace("-POSE", "").replace("_POSE", "")
            return "idle" if clean == "IDLE" else clean
        return value


def parse_sheet(data: str | dict) -> CharacterSheet:
    """Разобрать JSON или словарь с понятным указанием ошибочных полей."""
    try:
        if isinstance(data, str):
            return CharacterSheet.model_validate_json(data)
        return CharacterSheet.model_validate(data)
    except ValidationError as error:
        problems = []
        for item in error.errors(include_input=False, include_url=False):
            field = ".".join(map(str, item["loc"]))
            detail = {"extra_forbidden": "неизвестное поле", "json_invalid": "некорректный JSON",
                      "literal_error": "допустимые значения " + item.get("ctx", {}).get("expected", "")}
            problems.append(f"{field or 'анкета'} — {detail.get(item['type'], item['msg'])}")
        raise ValueError("Ошибка CharacterSheet v2. " + "; ".join(problems)) from error
