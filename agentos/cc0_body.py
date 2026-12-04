"""Закреплённые CC0 файлы MakeHuman, которые владелец размещает локально."""

FILES = {
    "base.obj": "8e761e6624b8f54536409135d1636da63b32486a90d4897f84e121d144f6fb4c",
    "caucasian-female-young.target": "118379f6e8ba9266247fdb8788a20e1df40a239f97ced0b9905bcbcc74f6e820",
    "caucasian-male-child.target": "401b9b0349c88dc7aacb81e71f67daf747fecde0f7fd7f3f6e10fb2ce5586d1e",
    "caucasian-male-young.target": "70e228ba7164737dae664454394536fc5935fa48d333c1a97d77e2dc6eacc5f5",
}
TARGETS = {"male": "caucasian-male-young.target", "female": "caucasian-female-young.target",
           "child": "caucasian-male-child.target"}


def stage_cc0(work, preset):
    import hashlib
    import os

    from .tools.base import ToolError
    from .tools.workspace import Workspace

    if not (root := os.environ.get("AGENTOS_CC0_BODY_DIR")):
        raise ToolError("Укажите каталог файлов CC0 в AGENTOS_CC0_BODY_DIR.")
    local = Workspace(root, create=False)
    for name, target in (("base.obj", "cc0-body.obj"), (TARGETS[preset], "cc0-body.target")):
        with local.open_file(name, "rb") as stream:
            content = stream.read(2_000_001)
        if hashlib.sha256(content).hexdigest() != FILES[name]:
            raise ToolError("CC0 файл не соответствует проверенной ревизии MakeHuman: " + name)
        with work.open_file(target, "wb") as stream:
            stream.write(content)
