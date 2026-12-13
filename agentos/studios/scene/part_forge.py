"""Декларативное подмножество генератора и журнал ручного допуска."""

import ast
import json
import math
import re
from datetime import UTC, datetime
from uuid import uuid4

from ...resources import read_script
from ...tools.base import ToolError
from ...tools.sandbox import DockerExecutor
from ...tools.workspace import Workspace
from .scene_tools import ASSET_IMAGE

SLOTS = {"head": ("brow", "Head"), "back": ("chest", "Chest"), "hand": ("palmL", "Hand.L")}
OPERATIONS = {"box": 6, "oval": 6, "bevel": 1, "mirror": 0, "array": 4,
              "subdivide": 1, "displace": 1}
# Каталог одобренных деталей задаёт вызывающий код: это результат работы
# владельца, а не данные дистрибутива, и живёт он рядом с кандидатами в
# AGENTOS_DATA (панель передаёт `<data_dir>/part-forge/library`).
LIBRARY_DIR = "library"
SLOT_RADII = {"head": .13, "back": .23, "hand": .12}


def parse_generator(source):
    if len(source) > 4000:
        raise ValueError("Слишком большой генератор")
    module = ast.parse(source)
    if len(module.body) != 1 or not isinstance(module.body[0], ast.FunctionDef):
        raise ValueError("Нужна ровно одна функция generate()")
    func = module.body[0]
    if (func.name != "generate" or func.decorator_list or func.returns or func.type_params
            or ast.dump(func.args) != ast.dump(ast.parse("def f(): pass").body[0].args)
            or len(func.body) != 1 or not isinstance(func.body[0], ast.Return)):
        raise ValueError("Функция должна содержать только return со списком операций")
    returned = func.body[0].value
    if not isinstance(returned, ast.List) or not 1 <= len(returned.elts) <= 16:
        raise ValueError("Нужен список из 1–16 операций")
    result = []
    for operation in returned.elts:
        if not isinstance(operation, ast.Tuple):
            raise TypeError("Операция должна быть литеральным кортежем")
        row = ast.literal_eval(operation)
        name = row[0] if row and isinstance(row[0], str) else ""
        if name not in OPERATIONS or len(row)-1 != OPERATIONS[name]:
            raise ValueError("Неизвестная операция или параметры")
        if any(type(value) not in (int, float) or not math.isfinite(value) or abs(value) > .22
               for value in row[1:] if name not in {"subdivide", "array"}):
            raise ValueError("Недопустимые числовые параметры")
        if name in {"box", "oval"} and not all(.003 <= size <= .18 for size in row[4:]):
            raise ValueError("Недопустимые размеры примитива")
        if name in {"bevel", "displace"} and not 0 <= row[1] <= .02:
            raise ValueError("Допуск модификатора 0–0.02")
        if name == "subdivide" and (type(row[1]) is not int or row[1] != 1):
            raise ValueError("Разрешён один уровень сглаживания")
        if name == "array" and (type(row[1]) is not int or not 2 <= row[1] <= 3 or any(
                type(x) not in (int, float) or not math.isfinite(x) or abs(x) > .12 for x in row[2:])):
            raise ValueError("Массив: 2–3 копии и ограниченный шаг")
        result.append(list(row))
    if result[0][0] not in {"box", "oval"}:
        raise ValueError("Начните с примитива")
    return result


def generate_candidate(root, project_id, prompt, slot, source, model, date, sandbox):
    recipe = parse_generator(source)
    identifier = "forge-" + uuid4().hex
    ws = Workspace(root / identifier)
    with ws.open_file("recipe.json", "w") as stream:
        json.dump({"recipe": recipe, "radius": SLOT_RADII[slot]}, stream)
    for name in ("blender_forge.py", "blender_asset.py"):
        with ws.open_file(name, "w") as stream:
            stream.write(read_script(name))
    executor = DockerExecutor(ws, ASSET_IMAGE, sandbox.memory, sandbox.cpus, False)
    run = executor.run("blender --background --factory-startup --threads 2 --python-exit-code 1 "
                       "--python /work/blender_forge.py", 80)
    if run.exit_code or not ws.resolve("front.png").is_file():
        raise ToolError("Геометрия кандидата не прошла проверку слота.")
    with ws.open_file("geometry.json") as stream:
        geometry = json.load(stream)
    record = {"id": identifier, "project_id": project_id, "prompt": prompt, "slot": slot, "recipe": recipe,
              "model": model, "date": date, "license": "Сгенерировано проектом AgentOS", "geometry": geometry}
    return ws, record


def approve(record, confirmed, library):
    """Записать одобренную деталь в каталог `library` (его задаёт вызывающий код)."""
    if not confirmed:
        raise PermissionError("Требуется подтверждение владельца.")
    if record.get("review", {}).get("score") != 5 or not record.get("geometry", {}).get("valid"):
        raise ValueError("Кандидат не прошёл геометрию и визуальную проверку.")
    identifier = record["id"]
    if not re.fullmatch(r"forge-[a-f0-9]{32}", identifier):
        raise ValueError("Недопустимый идентификатор")
    public = {key: value for key, value in record.items() if key != "project_id"}
    with Workspace(library).open_file(identifier + ".json", "xb") as stream:
        stream.write(json.dumps(public, ensure_ascii=False, indent=2).encode("utf-8"))
    return public


def approved_parts(prompt, features, library=None):
    """Подходящие одобренные детали. Каталог не задан или его нет — деталей нет."""
    if library is None or not library.is_dir():
        return []
    ws = Workspace(library, create=False)
    requested = {part.strip().casefold() for part in features}
    text = prompt.casefold()
    matches = []
    for path in sorted(library.glob("forge-*.json")):
        if len(matches) >= 4:
            break
        try:
            with ws.open_file(path.name) as stream:
                row = json.loads(stream.read(16000))
            if row["id"] not in text and row["prompt"].strip().casefold() not in requested:
                continue
            recipe = parse_generator("def generate():\n    return " + repr([tuple(item) for item in row["recipe"]]))
            mark, bone = SLOTS[row["slot"]]
            matches.append(row | {"recipe": recipe, "mark": mark, "bone": bone, "radius": SLOT_RADII[row["slot"]]})
        except (OSError, ValueError, TypeError, KeyError, ToolError, SyntaxError):
            continue
    return matches


def audit_timestamp():
    return datetime.now(UTC).isoformat()
