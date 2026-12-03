import pytest

from agentos.character_sheet import CharacterSheet, parse_sheet


def test_roundtrip_slots_and_defaults():
    sheet = parse_sheet({
        "pose": "t-pose", "body": {"style": "mid", "height_m": 1.65, "build": "slim"},
        "headwear": {"id": "hood"}, "cloak": {"id": "cloak_long", "leaves": True},
        "bag": {"id": "belt_pouch"}, "footwear": {"id": "boots", "material": "leather"},
        "accessories": [{"id": "staff"}, {"id": "leaf_wreath", "color": "#556677"}],
    })
    assert sheet.version == 2 and sheet.pose == "T" and sheet.cloak.leaves
    assert sheet.torso.id == "tunic" and sheet.legs.id == "trousers"
    assert parse_sheet(sheet.model_dump_json()) == sheet


@pytest.mark.parametrize(("data", "message"), [
    ({"headwear": {"id": "helmet"}}, "hood, cap, leaf_wreath"),
    ({"cloak": {"id": "tunic"}}, "cloak_short, cloak_long"),
    ({"torso": {"id": "hood"}}, "tunic, jacket, chest_armor"),
    ({"body": {"height_m": -1}}, "body.height_m"),
    ({"body": {"style": "cel-shaded"}}, "body.style"),
    ({"wings": {}}, "неизвестное поле"),
    ({"accessories": [{"id": "sword"}, {"id": "sword"}]}, "несколько раз"),
    ("{bad", "некорректный JSON"),
])
def test_invalid_sheet(data, message):
    with pytest.raises(ValueError, match=message):
        parse_sheet(data)


def test_assignment_is_validated():
    sheet = CharacterSheet()
    with pytest.raises(ValueError, match="допустим|literal_error"):
        sheet.pose = "stride"


def test_model_schema_lists_ids_for_each_slot():
    schema = CharacterSheet.model_json_schema()
    torso = schema["$defs"]["TorsoPart"]
    assert torso["properties"]["id"]["enum"] == ["tunic", "jacket", "chest_armor"]
    assert schema["$defs"]["AccessoriesPart"]["properties"]["id"]["enum"] == [
        "pauldron", "staff", "sword", "shield", "bow", "leaf_wreath", "backpack",
    ]
