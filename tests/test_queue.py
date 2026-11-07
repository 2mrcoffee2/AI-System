from agentos.queue import TaskQueue
from agentos.state import Store


def test_queue_survives_new_store_instance(tmp_path):
    path = tmp_path / "state.sqlite"
    first = TaskQueue(Store(path))
    task_id = first.add("создать модуль")
    second = TaskQueue(Store(path))
    assert second.list()[0]["id"] == task_id

    class FakeService:
        def __init__(self, router, data_dir):
            self.store = Store(path)

        def run(self, **kwargs):
            self.store.transition(kwargs["resume"], "done")

    assert second.run_next(None, service_factory=FakeService) == task_id
    assert second.list() == []
