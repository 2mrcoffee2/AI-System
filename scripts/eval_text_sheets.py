"""Проверить русские и английские описания через рабочий подбор анкеты."""

import argparse
import json
import time

from agentos.core.config import load_config
from agentos.core.router import AgentOSError, Router
from agentos.studios.scene.character_kit import prepare_kit

# Явно запрошенные свойства и запреты заданы независимо от словаря интерпретатора.
CASES = [
    ("Друид в плаще с листьями и посохом", "cloak_long leaves staff", ""),
    ("Эльф-лучник с луком, без плаща", "elf bow", "cloak_long cloak_short"),
    ("Гном-кузнец с бородой в перчатках", "dwarf beard gloves", ""),
    ("Орк-воин с мечом и щитом", "orc sword shield", ""),
    ("Ребёнок в шапке, без оружия", "child cap", "bow sword staff"),
    ("Рыцарь в броне и шлеме", "chest_armor helmet", ""),
    ("Маг в капюшоне с посохом", "hood staff", ""),
    ("Торговка с сумкой и в юбке", "shoulder_bag skirt", ""),
    ("Робот с забралом", "robot visor", ""),
    ("Лиса без седла", "fox", "saddle"),
    ("Волк в бронежилете", "wolf animal_armor", ""),
    ("Лошадь с седлом", "horse saddle", ""),
    ("Курьер с рюкзаком в сапогах", "backpack boots", ""),
    ("Страж с наручами и щитом", "bracers shield", ""),
    ("Улыбающийся эльф в куртке", "smile elf jacket", ""),
    ("Forest druid with a leafy cloak", "cloak_long leaves", ""),
    ("Elven archer carrying a bow, no cloak", "elf bow", "cloak_short cloak_long"),
    ("Dwarf smith with beard and gloves", "dwarf beard gloves", ""),
    ("Orc warrior with a sword and shield", "orc sword shield", ""),
    ("Child in a cap, no weapons", "child cap", "bow sword staff"),
    ("Knight with helmet and armor", "helmet chest_armor", ""),
    ("Mage with hood and staff", "hood staff", ""),
    ("Woman merchant with a shoulder bag and skirt", "shoulder_bag skirt feminine", ""),
    ("Robot with a visor", "robot visor", ""),
    ("Fox without a saddle", "fox", "saddle"),
    ("Wolf with animal armor", "wolf animal_armor", ""),
    ("Horse with saddle", "horse saddle", ""),
    ("Courier with a backpack and boots", "backpack boots", ""),
    ("Guard wearing bracers and a shield", "bracers shield", ""),
    ("Smiling elf in a jacket", "smile elf jacket", ""),
]


def features(sheet):
    values = {sheet["creature"], sheet["creature_gear"], sheet["body"]["species"],
              sheet["body"]["expression"], sheet["body"]["build"]}
    for value in sheet.values():
        for part in value if isinstance(value, list) else [value]:
            if isinstance(part, dict) and "id" in part:
                values.add(part["id"])
                if part.get("leaves"):
                    values.add("leaves")
    return values - {None}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--rules", action="store_true")
    args = parser.parse_args()
    router = None if args.rules else Router(load_config())
    for prompt, expected, forbidden in CASES:
        start = time.monotonic()
        try:
            result = prepare_kit(prompt, [], None, router, lambda *_: None)
            found = features(result["spec"])
            mode = result["interpreter"]
        except (ValueError, AgentOSError, OSError) as error:
            found, mode = set(), type(error).__name__
        expected, forbidden = set(expected.split()), set(forbidden.split())
        defaults = {"human", "neutral", "balanced", "trousers", "tunic", "shoes", "stocky", "slim", "heavy"}
        print(json.dumps({"prompt": prompt, "expected": sorted(expected), "forbidden": sorted(forbidden),
                              "missing": sorted(expected-found), "violations": sorted(found & forbidden),
                              "extra": sorted(found-expected-defaults), "mode": mode,
                              "seconds": round(time.monotonic()-start, 3)}, ensure_ascii=False), flush=True)
