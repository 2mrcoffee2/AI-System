import pytest

from agentos.tools import Snapshots
from agentos.tools.base import ToolError, ToolRegistry
from agentos.tools.fs import register_fs_tools
from agentos.tools.workspace import Workspace


@pytest.mark.parametrize('name', ['../escape', '/absolute', 'C:/secret', '.git/config', '.env', '.env.local'])
def test_reject_unsafe_paths(tmp_path, name):
    with pytest.raises(ToolError):
        Workspace(tmp_path).resolve(name)


@pytest.mark.security
def test_snapshot_and_rollback_preserve_case_insensitive_env_exclusion(tmp_path):
    ws = Workspace(tmp_path / "work")
    secret = ws.root / ".ENV.LOCAL"
    secret.write_text("контрольное значение", encoding="utf-8")
    snapshots = Snapshots(ws, tmp_path / "snapshots.git")
    snapshots.ensure_repo(capture_baseline=True)
    (ws.root / "code.py").write_text("value = 42\n", encoding="utf-8")
    snapshots.snapshot("результат")
    assert ".ENV" not in snapshots.panel_result()["diff"]
    assert ".ENV" not in snapshots._git("ls-tree", "-r", "HEAD")
    snapshots.rollback(snapshots.baseline())
    assert secret.read_text(encoding="utf-8") == "контрольное значение"

def test_walk_does_not_read_symlink(tmp_path):
    root = tmp_path / 'project'
    ws = Workspace(root)
    secret = tmp_path / 'secret.txt'
    secret.write_text('private-marker')
    try:
        (root / 'link.txt').symlink_to(secret)
    except OSError:
        pytest.skip('Создание symlink недоступно')
    reg = ToolRegistry()
    register_fs_tools(reg, ws)
    assert not reg.call('read_file', {'path': 'link.txt'}).ok
    assert 'private-marker' not in reg.call('search', {'pattern': 'private-marker'}).output
    assert 'link.txt' not in reg.call('list_dir', {}).output


@pytest.mark.security
@pytest.mark.parametrize('tool', ['read_file', 'write_file'])
def test_file_swap_after_path_check_cannot_escape(tmp_path, monkeypatch, tool):
    ws = Workspace(tmp_path / 'project')
    outside = tmp_path / 'outside.txt'
    outside.write_text('private-marker', encoding='utf-8')
    inside = ws.root / 'file.txt'
    inside.write_text('public', encoding='utf-8')
    original = ws.resolve
    calls = 0

    def swap_after_check(rel, **kwargs):
        nonlocal calls
        result = original(rel, **kwargs)
        calls += 1
        if calls == 2:
            inside.unlink()
            inside.symlink_to(outside)
        return result

    monkeypatch.setattr(ws, 'resolve', swap_after_check)
    reg = ToolRegistry()
    register_fs_tools(reg, ws)
    args = {'path': 'file.txt', 'content': 'overwritten'} if tool == 'write_file' else {'path': 'file.txt'}
    result = reg.call(tool, args)
    assert not result.ok
    assert 'private-marker' not in result.output
    assert outside.read_text(encoding='utf-8') == 'private-marker'


@pytest.mark.security
def test_directory_swap_after_check_cannot_be_listed(tmp_path, monkeypatch):
    ws = Workspace(tmp_path / 'project')
    directory = ws.root / 'inside'
    directory.mkdir()
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'private-marker.txt').write_text('secret', encoding='utf-8')
    original = ws.resolve
    calls = 0

    def swap_after_check(rel, **kwargs):
        nonlocal calls
        result = original(rel, **kwargs)
        calls += 1
        if rel == 'inside' and calls == 2:
            directory.rmdir()
            directory.symlink_to(outside, target_is_directory=True)
        return result

    monkeypatch.setattr(ws, 'resolve', swap_after_check)
    reg = ToolRegistry()
    register_fs_tools(reg, ws)
    result = reg.call('list_dir', {'path': 'inside'})
    assert not result.ok
    assert 'private-marker' not in result.output
