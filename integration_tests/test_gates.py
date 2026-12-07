"""T19.5 вживую: команды ранних ступеней работают в образе песочницы, в том числе только для чтения."""

import pytest

from agentos.agent import gates
from agentos.core import stacks
from agentos.tools import DockerExecutor, Workspace

pytestmark = pytest.mark.docker
PY = stacks.require("python")


def test_fast_and_targeted_gates_in_sandbox(tmp_path):
    ws = Workspace(tmp_path / "work")
    with ws.open_file("calc.py", "w") as stream:
        stream.write("def total(values):\n    return sum(values)\n")
    (ws.root / "tests").mkdir()
    with ws.open_file("tests/test_calc.py", "w") as stream:
        stream.write("from calc import total\n\ndef test_sum():\n    assert total([1, 2]) == 3\n")
    ex = DockerExecutor(ws, "agentos-sandbox:py", read_only_workspace=True)
    changed = ["calc.py", "tests/test_calc.py"]
    assert ex.run(gates.fast_command(PY, ws.root, changed), 60).exit_code == 0
    targeted = gates.targeted_command(gates.targeted_tests(PY, ws.root, changed, []))
    result = ex.run(targeted, 60)  # python -m добавляет /work в sys.path, как у полного набора
    assert result.exit_code == 0 and "1 passed" in result.stdout

    with ws.open_file("calc.py", "w") as stream:
        stream.write("def total(values)\n    return undefined_name\n")
    broken = ex.run(gates.fast_command(PY, ws.root, changed), 60)
    assert broken.exit_code != 0 and "SyntaxError" in broken.stdout + broken.stderr
    with ws.open_file("calc.py", "w") as stream:
        stream.write("def total(values):\n    return undefined_name\n")
    undefined = ex.run(gates.fast_command(PY, ws.root, changed), 60)
    assert undefined.exit_code != 0 and "F821" in undefined.stdout
    assert not list(ws.root.rglob("__pycache__"))
