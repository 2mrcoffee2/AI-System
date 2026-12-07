from types import SimpleNamespace

from agentos.core.model_manager import ModelManager


def test_switch_unloads_previous_heavy_model():
    class Fake:
        cfg = SimpleNamespace(roles={"coder": object(), "heavy": object()})

        def __init__(self):
            self.unloaded = []

        def role(self, name):
            return SimpleNamespace(model={"coder": "coder-model", "heavy": "heavy-model"}[name])

        def running(self):
            return [{"name": "coder-model"}]

        def unload(self, model):
            self.unloaded.append(model)

    router = Fake()
    manager = ModelManager(router)
    assert manager.switch("heavy") == ["coder-model"]
    assert router.unloaded == ["coder-model"]
    manager.record_load("heavy", 42.0)
    assert manager.load_seconds["heavy"] == [42.0]
