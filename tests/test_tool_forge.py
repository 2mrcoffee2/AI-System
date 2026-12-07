import pytest

from agentos.agent.forge.forge import ToolManifest
from agentos.agent.forge.generated_registry import GeneratedRegistry
from agentos.agent.forge.tool_forge import ToolForge, scan_generated_source
from agentos.core.config import SandboxCfg
from agentos.tools import ToolError, Workspace
from agentos.tools.sandbox import ExecResult


def test_static_scan_rejects_host_execution():
    with pytest.raises(ToolError, match="Запрещённый импорт"):
        scan_generated_source("import os\nos.system('whoami')")
    with pytest.raises(ToolError, match="Запрещённый вызов"):
        scan_generated_source("eval('1+1')")


def test_forge_writes_tests_before_implementation(tmp_path):
    class FakeModel:
        def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    class FakeExecutor:
        def __init__(self, ws, image, memory, cpus, allow_network):
            assert not allow_network

        def run_tool_tests(self, directory, timeout):
            assert (directory / "tests" / "test_tool.py").is_file()
            assert (directory / "main.py").is_file()
            return ExecResult(0, "1 passed", "")

    registry = GeneratedRegistry(tmp_path / "generated", tmp_path / "index.sqlite", FakeModel())
    ws = Workspace(tmp_path / "work")
    manifest = ToolManifest(name="sample", version="0.1.0", description="пример инструмента",
                            input_schema={"type": "object"}, output_schema={"type": "object"})
    order = []

    def tests(_):
        order.append("tests")
        return "def test_tool(): assert True\n"

    def code(_, test_source):
        assert order == ["tests"]
        order.append("code")
        return "print('{}')\n"

    forge = ToolForge(registry, ws, SandboxCfg(), executor_factory=FakeExecutor)
    result = forge.create(manifest, tests, code, lambda path: True)
    assert order == ["tests", "code"]
    assert result.events.index("tests") < result.events.index("code")
    assert result.events[-1] == "register"
    assert (registry.directory / "sample" / "main.py").is_file()


def test_extended_tool_limits_require_creation_approval(tmp_path):
    class FakeExecutor:
        def __init__(self, *_):
            pass

        def run_tool_tests(self, *args):
            return ExecResult(0, "", "")

    registry = GeneratedRegistry(tmp_path / "generated", tmp_path / "index.sqlite", None, use_memory=False)
    forge = ToolForge(registry, Workspace(tmp_path / "work"), SandboxCfg(), executor_factory=FakeExecutor)
    manifest = ToolManifest(name="large", version="1.0.0", description="длительная проверка",
                            input_schema={"type": "object"}, output_schema={"type": "object"},
                            limits={"timeout_s": 1800, "max_output_kb": 256})
    args = (manifest, lambda _: "def test_tool(): assert True", lambda *_: "print('{}')", lambda _: True)
    with pytest.raises(ToolError, match="подтверждения"):
        forge.create(*args)
    assert not (registry.directory / "large").exists()
    seen = []
    result = forge.create(*args, confirm_limits=lambda spec: not seen.append(spec.limits.timeout_s))
    assert seen == [1800]
    assert result.manifest.approved_limits == manifest.limits
