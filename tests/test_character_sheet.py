import pytest

from agentos.studios.scene.character_sheet import CharacterSheet, parse_sheet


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
    ({"headwear": {"id": "space_helmet"}}, "hood, cap, leaf_wreath"),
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


@pytest.mark.parametrize("species", ["elf", "dwarf", "orc"])
@pytest.mark.parametrize(("instruction", "key", "value"), [
    ("сделай плащ короче", "cloak", "cloak_short"),
    ("добавь шлем", "headwear", "helmet"),
    ("убери посох", "accessories", ["shield"]),
    ("сделай выше", "body", "height_m"),
    ("добавь улыбку", "body", "expression"),
])
def test_targeted_revision(species, instruction, key, value):
    import copy

    from agentos.studios.scene.character_kit import edit_sheet

    original = CharacterSheet(body={"species": species}, seed=371, cloak={"id": "cloak_long"},
                              accessories=[{"id": "staff"}, {"id": "shield"}]).model_dump()
    expected = copy.deepcopy(original)
    if key == "cloak":
        expected[key]["id"] = value
    elif key == "headwear":
        expected[key] = {"id": value, "color": None, "material": None, "scale": 1.}
    elif key == "accessories":
        expected[key] = expected[key][1:]
    else:
        expected[key][value] = round(original[key][value]+.1, 3) if value == "height_m" else "smile"
    assert edit_sheet(original, instruction) == expected
    assert original["headwear"] is None and original["cloak"]["id"] == "cloak_long"


def test_named_skin_hair_and_eye_colors():
    sheet = parse_sheet({"body": {"skin": "deep", "eyes": "blue"},
                         "hair": {"id": "hair_short", "color": "blond"},
                         "torso": {"id": "jacket", "color": "#AA2244"}})
    assert [sheet.body.skin, sheet.body.eyes, sheet.hair.color, sheet.torso.color] == [
        "#694532", "#5189AF", "#D8BC83", "#AA2244"]


def test_cloak_length_is_independent_of_hair_length():
    from agentos.studios.scene.character_kit import prepare_kit

    for text, cloak, hair in [
        ("Orc with long cloak and short hair", "cloak_long", "hair_short"),
        ("Elf with short cloak and long hair", "cloak_short", "hair_long"),
    ]:
        data = prepare_kit(text, [], None, None, lambda *_: None)["spec"]
        assert (data["cloak"]["id"], data["hair"]["id"]) == (cloak, hair)
