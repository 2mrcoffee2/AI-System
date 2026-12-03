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
)

Color = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
Style = Literal["low", "mid"]
Surface = Literal["cloth", "leather", "metal", "wood", "foliage"]
PART_IDS = {
    "hair": ("hair_short", "hair_long", "hair_bun"),
    "headwear": ("hood", "cap", "leaf_wreath"),
    "torso": ("tunic", "jacket", "chest_armor"),
    "cloak": ("cloak_short", "cloak_long"),
    "belt": ("belt",),
    "bag": ("belt_pouch", "shoulder_bag", "backpack"),
    "legs": ("trousers", "skirt", "kilt"),
    "footwear": ("boots", "shoes"),
    "hands": ("gloves", "bracers"),
    "accessories": ("pauldron", "staff", "sword", "shield", "bow", "leaf_wreath", "backpack"),
}


class SlotModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class Body(SlotModel):
    height_m: float = Field(default=1.75, ge=0.45, le=3.0)
    build: Literal["slim", "balanced", "stocky"] = "balanced"
    head_scale: float = Field(default=1, ge=0.88, le=1.23)
    limb_scale: float = Field(default=1, ge=0.83, le=1.17)
    style: Style = "low"
    chibi: bool = False
    skin: Color = "#BA8267"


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


HairPart = slot_part("hair")
HeadwearPart = slot_part("headwear")
TorsoPart = slot_part("torso")
CloakPart = slot_part("cloak", Cloak)
BeltPart = slot_part("belt")
BagPart = slot_part("bag")
LegsPart = slot_part("legs")
FootwearPart = slot_part("footwear")
HandsPart = slot_part("hands")
AccessoryPart = slot_part("accessories")


class CharacterSheet(SlotModel):
    """Версия 2. Каждый слот принимает идентификаторы из каталога."""

    version: Literal[2] = 2
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)] = "Персонаж"
    body: Body = Field(default_factory=Body)
    pose: Literal["A", "T"] = "A"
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
            return value.strip().upper().replace("-POSE", "").replace("_POSE", "")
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
