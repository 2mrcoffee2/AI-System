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


def test_migration_preserves_old_task(tmp_path):
    path = tmp_path / "state.sqlite"
    old = Store(path)
    task_id = old.create("исходная задача")
    with old.connection() as db:
        db.execute("DROP TABLE steps")
        db.execute("DROP TABLE summaries")
        db.execute("DROP TABLE recipes")
        db.execute("DROP TABLE generated_usage")
        db.execute("PRAGMA user_version=2")
    migrated = Store(path)
    assert migrated.task(task_id)["request"] == "исходная задача"
    migrated.save_step(task_id, "step-1", "done", {"files": ["a.py"]})
    migrated.save_summary(task_id, "сводка")
    migrated.save_recipe("python-cli", "рецепт")
    with migrated.connection() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 9
    assert migrated.recipes()[0]["name"] == "python-cli"
