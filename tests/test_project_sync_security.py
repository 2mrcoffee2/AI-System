"""Проверки границ импорта Windows-проекта."""

import pytest

from agentos.project_sync import ProjectSync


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
