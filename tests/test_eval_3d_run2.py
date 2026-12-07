"""Исполняемый набор второго прогона."""

from collections import Counter
from pathlib import Path

from agentos.studios.scene.eval_3d import dry_run, load_requests, runs_on
from agentos.studios.scene.prop_sheet import prop_kind
from agentos.studios.scene.scene_templates import VERSIONS

DATA = Path(__file__).parents[1] / "evals" / "3d" / "run2.json"


def test_run2_requests_resolve_from_catalogs():
    requests = load_requests(DATA)
    assert Counter(row.mode for row in requests) == {"print": 10, "prop": 10}
    for row in requests:
        assert runs_on(row, "run2")
        if row.mode == "print":
            assert VERSIONS[row.template_id][0].model_validate(row.template_parameters)
        else:
            assert prop_kind(row.prompt)
    assert "20 строк × 4 вида" in dry_run(requests, path="run2")[-1]
