import os
from pathlib import Path
import pytest
from agentos.tools.workspace import Workspace
from agentos.tools.base import ToolError, ToolRegistry
from agentos.tools.fs import register_fs_tools

@pytest.mark.parametrize('name', ['../escape', '/absolute', 'C:/secret', '.git/config', '.env', '.env.local'])
def test_reject_unsafe_paths(tmp_path, name):
    with pytest.raises(ToolError):
        Workspace(tmp_path).resolve(name)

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
