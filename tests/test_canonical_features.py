"""Регрессии снимков, версий и анатомии персонажей."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from agentos.agent.coding_sprint import (
    Repair,
    apply_repair,
    collapse_plan,
    useful_command,
    worker_context,
)
from agentos.agent.planner import Plan, PlanStep
from agentos.core.state import Store
from agentos.studios.scene.model_versions import assign, details, reserve, safe_title
from agentos.studios.scene.scene_asset import explicit_design
from agentos.tools.base import ToolError


def test_fox_pose_and_body_are_independent():
    prompt = ("Simple low poly 3D model of a cute stylized fox mascot standing on two legs, A-pose, "
              "clean minimal polygons, flat color palette, smooth silhouette, no fur details, game asset, plain white background.")
    assert explicit_design(prompt) | {"kind":"humanoid", "pose":"a_pose"} == explicit_design(prompt)
    assert explicit_design(prompt)["white_background"]
    assert explicit_design("A red fox on four legs in a forest")["kind"] == "quadruped"


def test_concurrent_version_numbers_and_casefold_collision(tmp_path):
    store = Store(tmp_path / "state.sqlite")
    with store.connection() as db:
        db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)",
                   ("p", "Test", r"C:\AgentOS\1", "/mnt/c/AgentOS/1", "direct", "confidential", "now"))

    def submit(prompt):
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            task = store.insert_task(db, prompt, "", "p", "scene")
            reserve(db, task, "p", prompt, {"backend":"blender"}, None)
            return assign(db, task, "Fox Mascot", [])

    with ThreadPoolExecutor(max_workers=3) as pool:
        versions = list(pool.map(submit, ["Same fox"] * 3))
    assert sorted(x["version"] for x in versions) == [1, 2, 3]
    assert len({x["model_id"] for x in versions}) == 1
    assert submit("Different fox")["folder"] == "Fox Mascot (2)"
    assert safe_title("CON.txt") == "" and safe_title(" ../ Лис: 🦊 ") == "Лис"
    with store.connection() as db:
        assert details(db, "absent") is None


def test_planning_groups_same_module_and_maps_dependencies():
    def step(id, files, deps=()):
        return PlanStep(id=id, title="Implement " + id, files=files,
                        depends_on=list(deps), verify_cmd="python acceptance.py")

    plan = collapse_plan(Plan(steps=[step("count", ["analytics.py"]), step("total", ["analytics.py"]),
                                    step("cli", ["app.py"], ["count", "total"])]))
    assert [s.id for s in plan.steps] == ["R01", "R02"]
    assert plan.steps[1].depends_on == ["R01"]
    assert not useful_command("git diff analytics.py")


def test_integration_repair_is_scoped_to_planned_files(tmp_path):
    (tmp_path / "acceptance.py").write_text("print('original check')", encoding="utf-8")
    (tmp_path / "app.py").write_text("print('old')", encoding="utf-8")
    repair = Repair(files=[
        {"path":"app.py","content":"print('new')"},
        {"path":"acceptance.py","content":"print('changed check')"},
    ])
    with pytest.raises(ToolError, match="неожиданный путь"):
        apply_repair(tmp_path, repair, ["app.py", "acceptance.py"], ["acceptance.py"])
    assert (tmp_path / "app.py").read_text() == "print('old')"
    repair.files.pop()
    apply_repair(tmp_path, repair, ["app.py"], ["acceptance.py"])
    context = worker_context(tmp_path, ["app.py"], ["acceptance.py"])
    assert "print('new')" in context and "print('original check')" in context
