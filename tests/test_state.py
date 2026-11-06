import pytest
from agentos.state import Store

def test_recovery_preserves_unknown_action(tmp_path):
    path = tmp_path / 'state.sqlite'
    store = Store(path)
    task = store.create('Запрос')
    store.transition(task, 'running')
    action = store.begin_action(task, {'tool': 'write_file'})
    restarted = Store(path)
    assert restarted.recover() == 1
    assert restarted.recover() == 0
    with restarted.connection() as db:
        assert db.execute('SELECT status FROM actions WHERE id=?', (action,)).fetchone()[0] == 'unknown'
    with pytest.raises(ValueError):
        restarted.finish_action(action, {})
    events = restarted.events(task)
    assert len(events) == 4
    assert len(restarted.events(task, after=events[-2]['sequence'])) == 1

def test_finished_action_survives_restart(tmp_path):
    store = Store(tmp_path / 'state.sqlite')
    task = store.create('Запрос')
    action = store.begin_action(task, {'tool': 'read_file'})
    store.finish_action(action, {'ok': True})
    assert Store(store.path).recover() == 0
    with pytest.raises(ValueError):
        store.finish_action(action, {})
