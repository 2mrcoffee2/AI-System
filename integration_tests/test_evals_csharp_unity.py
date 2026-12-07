"""T18.8: эталоны evals проходят скрытые проверки, пустые решения — нет (нужен образ dotnet)."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from agentos.agent.evals import eval_executor, load_eval_task, validate_reference

pytestmark = pytest.mark.docker
ROOT = Path(__file__).parents[1] / "evals"
SANDBOX = SimpleNamespace(image="agentos-sandbox:py", memory="2g", cpus=2.0)


@pytest.mark.parametrize("path", sorted([*ROOT.glob("csharp/*"), *ROOT.glob("unity/*")]),
                         ids=lambda path: f"{path.parent.name}/{path.name}")
def test_reference_passes_and_empty_fails(path):
    task = load_eval_task(path)
    reference_ok, empty_fails = validate_reference(task, lambda ws: eval_executor(task, ws, SANDBOX))
    assert reference_ok and empty_fails
