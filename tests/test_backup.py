import tarfile

import pytest

from agentos.core.backup import (
    RestoreError,
    backup_sources,
    create_backup,
    restore_backup,
)


@pytest.fixture
def layout(tmp_path):
    cfg_root = tmp_path / "project"
    data_dir = tmp_path / "data"
    (cfg_root / "skills").mkdir(parents=True)
    (cfg_root / "tools" / "generated" / "greet").mkdir(parents=True)
    data_dir.mkdir()
    (cfg_root / "config.yaml").write_text("roles: {}\n", encoding="utf-8")
    (cfg_root / "config.local.yaml").write_text("roles: {}\n", encoding="utf-8")
    (cfg_root / ".env").write_text("TELEGRAM_BOT_TOKEN=super-secret\n", encoding="utf-8")
    (cfg_root / "skills" / "recipe.md").write_text("# рецепт\n", encoding="utf-8")
    (cfg_root / "tools" / "generated" / "greet" / "tool.py").write_text("def run(): pass\n", encoding="utf-8")
    (data_dir / "state.sqlite").write_text("база", encoding="utf-8")
    (data_dir / "communications.sqlite").write_text("почта", encoding="utf-8")
    return cfg_root, data_dir


def test_backup_sources_excludes_env(layout):
    cfg_root, data_dir = layout
    names = [name for name, _ in backup_sources(cfg_root, data_dir)]
    assert ".env" not in names
    assert "config.yaml" in names
    assert "config.local.yaml" in names
    assert "data/state.sqlite" in names
    assert "data/communications.sqlite" in names
    assert "skills/recipe.md" in names
    assert "tools/generated/greet/tool.py" in names


def test_archive_never_contains_secret_value(layout, tmp_path):
    cfg_root, data_dir = layout
    archive = create_backup(cfg_root, data_dir, tmp_path / "out" / "backup.tar.gz")
    with tarfile.open(archive, "r:gz") as tar:
        names = tar.getnames()
        assert ".env" not in names
        for member in tar.getmembers():
            if member.isfile():
                content = tar.extractfile(member).read()
                assert b"super-secret" not in content


def test_restore_recreates_files_without_env(layout, tmp_path):
    cfg_root, data_dir = layout
    archive = create_backup(cfg_root, data_dir, tmp_path / "backup.tar.gz")
    restore_root = tmp_path / "restored"
    restore_data = tmp_path / "restored-data"
    restored = restore_backup(archive, restore_root, restore_data)
    assert "data/state.sqlite" in restored
    assert (restore_data / "state.sqlite").read_text(encoding="utf-8") == "база"
    assert (restore_root / "skills" / "recipe.md").is_file()
    assert (restore_root / "tools" / "generated" / "greet" / "tool.py").is_file()
    assert not (restore_root / ".env").exists()


def test_restore_rejects_path_traversal(tmp_path):
    malicious = tmp_path / "evil.tar.gz"
    with tarfile.open(malicious, "w:gz") as tar:
        payload = tmp_path / "payload.txt"
        payload.write_text("x", encoding="utf-8")
        tar.add(payload, arcname="../outside.txt")
    with pytest.raises(RestoreError):
        restore_backup(malicious, tmp_path / "root", tmp_path / "data")


def test_restore_rejects_env_member(tmp_path):
    malicious = tmp_path / "evil.tar.gz"
    with tarfile.open(malicious, "w:gz") as tar:
        payload = tmp_path / "payload.txt"
        payload.write_text("TOKEN=x", encoding="utf-8")
        tar.add(payload, arcname=".env")
    with pytest.raises(RestoreError):
        restore_backup(malicious, tmp_path / "root", tmp_path / "data")
