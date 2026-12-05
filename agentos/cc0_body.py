"""Закреплённые CC0 файлы MakeHuman, которые владелец размещает локально."""

import hashlib
import os
from pathlib import Path

from .tools.base import ToolError
from .tools.workspace import Workspace

REVISION = "a8bc2d54ff0ac92e78ff71431b1023eda42bf482"
FILES = {
    "base.obj": "8e761e6624b8f54536409135d1636da63b32486a90d4897f84e121d144f6fb4c",
    "caucasian-female-young.target": "118379f6e8ba9266247fdb8788a20e1df40a239f97ced0b9905bcbcc74f6e820",
    "caucasian-male-child.target": "401b9b0349c88dc7aacb81e71f67daf747fecde0f7fd7f3f6e10fb2ce5586d1e",
    "caucasian-male-young.target": "70e228ba7164737dae664454394536fc5935fa48d333c1a97d77e2dc6eacc5f5",
}
TARGETS = {"male": "caucasian-male-young.target", "female": "caucasian-female-young.target",
           "child": "caucasian-male-child.target"}


def verified_cc0(root, name):
    root = root or os.environ.get("AGENTOS_CC0_BODY_DIR")
    if not root:
        raise ToolError("Укажите каталог файлов CC0 в AGENTOS_CC0_BODY_DIR.")
    local = Workspace(root, create=False)
    with local.open_file(name, "rb") as stream:
        content = stream.read(2_000_001)
    if hashlib.sha256(content).hexdigest() != FILES[name]:
        raise ToolError("CC0 файл не соответствует проверенной ревизии MakeHuman: " + name)
    return content


def cc0_available(root):
    try:
        for name in FILES:
            verified_cc0(root, name)
    except (OSError, ToolError, ValueError):
        return False
    return True


def body_origin(preset):
    if not preset:
        return {"type": "own", "source": "AgentOS", "license": "Собственная работа проекта",
                "version": "CharacterSheet v2", "attribution": None}
    attribution = Path(__file__).resolve().parents[1] / "licenses" / "ATTRIBUTION.md"
    return {"type": "makehuman", "source": "MakeHuman Community", "license": "CC0 1.0",
            "version": REVISION, "preset": preset, "attribution": "licenses/ATTRIBUTION.md" if attribution.is_file() else None}


def stage_cc0(work, preset, root=None):
    for name, target in (("base.obj", "cc0-body.obj"), (TARGETS[preset], "cc0-body.target")):
        content = verified_cc0(root, name)
        with work.open_file(target, "wb") as stream:
            stream.write(content)
