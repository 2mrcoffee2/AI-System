"""Проверки границ импорта Windows-проекта."""

import pytest

from agentos.core.sync_fs import SyncFiles
from agentos.projects.project_sync import ProjectSync


@pytest.mark.security
def test_mirror_skips_secrets_and_service_directories_case_insensitively(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "main.py").write_text("value = 1\n", encoding="utf-8")
    (source / ".ENV").write_text("secret", encoding="utf-8")
    hidden = source / ".GIT"
    hidden.mkdir()
    (hidden / "config").write_text("secret", encoding="utf-8")
    sync = ProjectSync(source, tmp_path / "work", tmp_path / "state")
    sync.sync_in()
    assert (sync.work / "main.py").is_file()
    assert not (sync.work / ".ENV").exists()
    assert not (sync.work / ".GIT").exists()


@pytest.mark.security
def test_mirror_skips_symlink_outside_source(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    external = tmp_path / "secret.txt"
    external.write_text("secret", encoding="utf-8")
    (source / "link.txt").symlink_to(external)
    sync = ProjectSync(source, tmp_path / "work", tmp_path / "state")
    sync.sync_in()
    assert not (sync.work / "link.txt").exists()


def test_sync_roundtrip_confirmation_conflict_and_trash(tmp_path):
    source = tmp_path / "исходник с пробелом"
    source.mkdir()
    (source / "a.txt").write_text("one", encoding="utf-8")
    sync = ProjectSync(source, tmp_path / "work", tmp_path / "state")
    sync.sync_in()
    (sync.work / "a.txt").write_text("two", encoding="utf-8")
    plan = sync.plan()
    assert sync.sync_out(plan["digest"], lambda _: False)["declined"]
    assert (source / "a.txt").read_text(encoding="utf-8") == "one"
    assert sync.sync_out(plan["digest"], lambda _: True)["applied"] == 1
    (source / "a.txt").write_text("external", encoding="utf-8")
    (sync.work / "a.txt").write_text("three", encoding="utf-8")
    conflict = sync.sync_out(sync.plan()["digest"], lambda _: True)
    assert conflict["conflicts"] == ["a.txt"]
    assert (source / "a.txt").read_text(encoding="utf-8") == "external"
    assert list(source.glob("*.agentos-conflict-*"))
    # Совпадающий исходник разрешает удаление с переносом в корзину.
    (source / "a.txt").write_text("two", encoding="utf-8")
    (sync.work / "a.txt").unlink()
    assert sync.sync_out(sync.plan()["digest"], lambda _: True)["applied"] == 1
    assert not (source / "a.txt").exists()
    assert next((source / ".agentos-trash").rglob("a.txt")).read_text(encoding="utf-8") == "two"


@pytest.mark.security
def test_sync_read_rejects_directory_swap_after_scan(tmp_path, monkeypatch):
    source, outside = tmp_path / "source", tmp_path / "outside"
    (source / "nested").mkdir(parents=True)
    outside.mkdir()
    (source / "nested" / "a.txt").write_text("safe", encoding="utf-8")
    (outside / "a.txt").write_text("private", encoding="utf-8")
    sync = ProjectSync(source, tmp_path / "work", tmp_path / "state")
    original = sync.input.read
    def replaced(relative):
        (source / "nested").rename(source / "saved")
        (source / "nested").symlink_to(outside, target_is_directory=True)
        return original(relative)
    monkeypatch.setattr(sync.input, "read", replaced)
    with pytest.raises(OSError):
        sync.sync_in()
    assert not (sync.work / "nested" / "a.txt").exists()


@pytest.mark.security
def test_sync_write_keeps_open_directory_after_swap(tmp_path, monkeypatch):
    import os
    root, outside = tmp_path / "root", tmp_path / "outside"
    (root / "nested").mkdir(parents=True)
    outside.mkdir()
    (outside / "a.txt").write_text("private", encoding="utf-8")
    tree = SyncFiles(root, 1000, lambda _: False)
    original = os.replace
    def replace(source, target, **kwargs):
        (root / "nested").rename(root / "saved")
        (root / "nested").symlink_to(outside, target_is_directory=True)
        return original(source, target, **kwargs)
    monkeypatch.setattr("agentos.core.sync_fs.os.replace", replace)
    tree.write("nested/a.txt", b"safe")
    assert (outside / "a.txt").read_text(encoding="utf-8") == "private"
    assert (root / "saved" / "a.txt").read_bytes() == b"safe"


@pytest.mark.security
def test_sync_out_trash_does_not_follow_external_link(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "a").write_bytes(b"data")
    sync = ProjectSync(source, tmp_path / "work", tmp_path / "state")
    sync.sync_in()
    (sync.work / "a").unlink()
    outside = tmp_path / "outside"
    outside.mkdir()
    (source / ".agentos-trash").symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError):
        sync.sync_out(sync.plan()["digest"], lambda _: True)
    assert (source / "a").read_bytes() == b"data"
    assert list(outside.iterdir()) == []


def test_disappeared_source_is_not_recreated_by_sync_out(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "a").write_bytes(b"one")
    sync = ProjectSync(source, tmp_path / "work", tmp_path / "state")
    sync.sync_in()
    (sync.work / "a").write_bytes(b"two")
    plan = sync.plan()
    (source / "a").unlink()
    source.rmdir()
    with pytest.raises(FileNotFoundError):
        sync.sync_out(plan["digest"], lambda _: True)
    assert not source.exists()


def test_sync_out_preserves_progress_after_partial_failure(tmp_path, monkeypatch):
    import json

    source = tmp_path / "source"
    source.mkdir()
    for name in ("a", "b"):
        (source / name).write_bytes(b"one")
    sync = ProjectSync(source, tmp_path / "work", tmp_path / "state")
    sync.sync_in()
    for name in ("a", "b"):
        (sync.work / name).write_bytes(b"two")
    plan = sync.plan()
    write = sync.input.write
    def interrupted(relative, data):
        if relative == "b":
            raise OSError("synthetic failure")
        write(relative, data)
    monkeypatch.setattr(sync.input, "write", interrupted)
    with pytest.raises(OSError):
        sync.sync_out(plan["digest"], lambda _: True)
    assert (source / "a").read_bytes() == b"two"
    assert (source / "b").read_bytes() == b"one"
    baseline = json.loads(sync.manifest.read_text(encoding="utf-8"))["files"]
    assert baseline["a"] != baseline["b"]
    assert [change["path"] for change in sync.plan()["changes"]] == ["b"]
