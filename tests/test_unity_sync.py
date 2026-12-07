"""T18.6: mirror для Unity-проекта — исключённые каталоги, пары скрипт и .meta."""

from pathlib import Path

import pytest

from agentos.projects.project_sync import ProjectSync, sync_profile, unity_allowed


def make_unity(root: Path) -> Path:
    files = {
        "Assets/Scripts/Player.cs": "class Player {}\n",
        "Assets/Scripts/Player.cs.meta": "fileFormatVersion: 2\nguid: 1111\n",
        "Assets/Scripts/Enemy.cs": "class Enemy {}\n",
        "Assets/Scripts/Enemy.cs.meta": "fileFormatVersion: 2\nguid: 2222\n",
        "Assets/Scripts.meta": "fileFormatVersion: 2\nguid: 3333\n",
        "Packages/manifest.json": "{}\n",
        "Packages/packages-lock.json": "{}\n",
        "Packages/com.local.pkg/package.json": "{}\n",
        "ProjectSettings/ProjectVersion.txt": "m_EditorVersion: 2022.3.20f1\n",
        "Library/ArtifactDB": "binary",
        "Temp/x.txt": "x",
        "Logs/log.txt": "x",
        "obj/Debug/a.dll": "x",
        "Builds/game.exe": "x",
        "UserSettings/EditorUserSettings.asset": "x",
        ".vs/state": "x",
        "Assets/Plugins/obj/x.txt": "x",
        "Assembly-CSharp.csproj": "<Project/>",
        "Game.sln": "x",
    }
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


@pytest.fixture
def unity_sync(tmp_path):
    source = make_unity(tmp_path / "Game")
    sync = ProjectSync(source, tmp_path / "work", tmp_path / "state")
    sync.sync_in()
    return sync


def listing(root: Path) -> list[str]:
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())


@pytest.mark.security
def test_unity_mirror_copies_only_assets_manifest_and_settings(unity_sync):
    assert unity_sync.profile == "unity"
    assert listing(unity_sync.work) == [
        "Assets/Scripts.meta", "Assets/Scripts/Enemy.cs", "Assets/Scripts/Enemy.cs.meta",
        "Assets/Scripts/Player.cs", "Assets/Scripts/Player.cs.meta", "Packages/manifest.json",
        "ProjectSettings/ProjectVersion.txt"]
    for name in ("Library/a", "Temp/a", "Logs/a", "obj/a", "Builds/a", "UserSettings/a", ".vs/a",
                 "Assets/Library/a", "Assets/x/OBJ/y", "Packages/packages-lock.json", "Game.sln"):
        assert not unity_allowed(name), name
    with pytest.raises(ValueError):
        unity_sync.output.write("Library/injected.txt", b"x")
    assert unity_allowed("Packages", True) and unity_allowed("Assets/Scripts", True)


def test_profile_detection(tmp_path):
    plain = tmp_path / "plain"
    (plain / "Assets").mkdir(parents=True)
    assert sync_profile(plain) == "default"
    marked = tmp_path / "marked"
    (marked / ".agentos").mkdir(parents=True)
    (marked / ".agentos" / "project.yaml").write_text("name: x\nstack: unity\n", encoding="utf-8")
    assert sync_profile(marked) == "unity"
    assert sync_profile(make_unity(tmp_path / "game")) == "unity"


def test_new_script_syncs_without_meta(unity_sync):
    (unity_sync.work / "Assets/Scripts/Door.cs").write_text("class Door {}\n", encoding="utf-8")
    plan = unity_sync.plan()
    assert [(change["path"], change["action"]) for change in plan["changes"]] == [("Assets/Scripts/Door.cs", "add")]
    result = unity_sync.sync_out(plan["digest"], lambda _: True)
    assert result == {"applied": 1, "conflicts": [], "declined": False}
    assert (unity_sync.source / "Assets/Scripts/Door.cs").is_file()
    assert not (unity_sync.source / "Assets/Scripts/Door.cs.meta").exists()


@pytest.mark.security
def test_agent_cannot_create_or_change_meta(unity_sync):
    source_meta = unity_sync.source / "Assets/Scripts/Player.cs.meta"
    original = source_meta.read_text(encoding="utf-8")
    (unity_sync.work / "Assets/Scripts/Player.cs.meta").write_text("guid: hacked\n", encoding="utf-8")
    (unity_sync.work / "Assets/Scripts/Door.cs.meta").write_text("guid: new\n", encoding="utf-8")
    (unity_sync.work / "Assets/Scripts/Player.cs").write_text("class Player { int hp; }\n", encoding="utf-8")
    plan = unity_sync.plan()
    blocked = {change["path"] for change in plan["changes"] if change.get("blocked")}
    assert blocked == {"Assets/Scripts/Player.cs.meta", "Assets/Scripts/Door.cs.meta"}
    result = unity_sync.sync_out(plan["digest"], lambda _: True)
    assert result["applied"] == 1 and sorted(result["blocked"]) == sorted(blocked)
    assert source_meta.read_text(encoding="utf-8") == original
    assert not (unity_sync.source / "Assets/Scripts/Door.cs.meta").exists()
    assert "int hp" in (unity_sync.source / "Assets/Scripts/Player.cs").read_text(encoding="utf-8")
    unity_sync.sync_in()
    assert (unity_sync.work / "Assets/Scripts/Player.cs.meta").read_text(encoding="utf-8") == original
    assert not (unity_sync.work / "Assets/Scripts/Door.cs.meta").exists()
    assert unity_sync.plan()["changes"] == []


@pytest.mark.security
def test_deleting_script_trashes_its_meta_together(unity_sync):
    (unity_sync.work / "Assets/Scripts/Enemy.cs").unlink()
    plan = unity_sync.plan()
    assert [(change["path"], change["action"], change.get("companion")) for change in plan["changes"]] == [
        ("Assets/Scripts/Enemy.cs", "delete", None),
        ("Assets/Scripts/Enemy.cs.meta", "delete", "Assets/Scripts/Enemy.cs")]
    assert unity_sync.sync_out(plan["digest"], lambda _: False)["declined"]
    assert (unity_sync.source / "Assets/Scripts/Enemy.cs.meta").exists()
    result = unity_sync.sync_out(plan["digest"], lambda _: True)
    assert result == {"applied": 2, "conflicts": [], "declined": False}
    assert not (unity_sync.source / "Assets/Scripts/Enemy.cs").exists()
    assert not (unity_sync.source / "Assets/Scripts/Enemy.cs.meta").exists()
    trash = list((unity_sync.source / ".agentos-trash").iterdir())
    assert len(trash) == 1
    assert listing(trash[0]) == ["Assets/Scripts/Enemy.cs", "Assets/Scripts/Enemy.cs.meta"]
    assert not (unity_sync.work / "Assets/Scripts/Enemy.cs.meta").exists()
    assert unity_sync.plan()["changes"] == []
    assert (unity_sync.source / "Assets/Scripts/Player.cs.meta").exists()


def test_meta_deleted_alone_is_blocked(unity_sync):
    (unity_sync.work / "Assets/Scripts/Player.cs.meta").unlink()
    plan = unity_sync.plan()
    assert [change.get("blocked") is not None for change in plan["changes"]] == [True]
    unity_sync.sync_out(plan["digest"], lambda _: True)
    assert (unity_sync.source / "Assets/Scripts/Player.cs.meta").exists()


def test_unity_conflict_works_as_in_s16(unity_sync):
    (unity_sync.work / "Assets/Scripts/Player.cs").write_text("class Player { int agent; }\n", encoding="utf-8")
    (unity_sync.source / "Assets/Scripts/Player.cs").write_text("class Player { int human; }\n", encoding="utf-8")
    plan = unity_sync.plan()
    result = unity_sync.sync_out(plan["digest"], lambda _: True)
    assert result["conflicts"] == ["Assets/Scripts/Player.cs"]
    assert "human" in (unity_sync.source / "Assets/Scripts/Player.cs").read_text(encoding="utf-8")
    conflict = [path for path in listing(unity_sync.source) if ".agentos-conflict-" in path]
    assert len(conflict) == 1 and conflict[0].startswith("Assets/Scripts/Player.cs.agentos-conflict-")


def test_default_projects_unchanged(tmp_path):
    source = tmp_path / "py"
    (source / "Library").mkdir(parents=True)
    (source / "Library" / "lib.py").write_text("x = 1\n", encoding="utf-8")
    (source / "a.py.meta").write_text("not unity\n", encoding="utf-8")
    sync = ProjectSync(source, tmp_path / "work", tmp_path / "state")
    sync.sync_in()
    assert sync.profile == "default"
    assert listing(sync.work) == ["Library/lib.py", "a.py.meta"]
    (sync.work / "a.py.meta").write_text("changed\n", encoding="utf-8")
    plan = sync.plan()
    assert not any(change.get("blocked") for change in plan["changes"])
