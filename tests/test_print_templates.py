import pytest

from agentos.studios.scene.print_templates import PRINT_DESIGNS, print_source
from agentos.studios.scene.scene_templates import (
    PLATE_ID,
    catalog,
    supported,
    template_record,
)


def test_catalog_and_source_generation():
    legacy = catalog()
    expanded = catalog(expanded=True)
    assert legacy[1]["id"] == PLATE_ID
    assert len(expanded) >= 15
    for identifier, design in PRINT_DESIGNS.items():
        defaults = design.schema()
        assert supported(template_record(defaults, template_id=identifier))
        assert b"$fn = 64;" in print_source(identifier, defaults)


@pytest.mark.parametrize(("identifier", "params"), [
    ("l-bracket", {"hole_mm": 15, "width_mm": 30}),
    ("lidded-box", {"width_mm": 10, "wall_mm": 8}),
    ("text-plate", {"label": "a\"; include <bad>"}),
    ("bushing", {"outer_mm": 8, "inner_mm": 8}),
    ("round-flange", {"pitch_mm": 36}),
    ("hose-adapter", {"small_mm": 41}),
    ("pipe-mount", {"wall_mm": True}),
])
def test_unsafe_or_colliding_parameters_rejected(identifier, params):
    with pytest.raises(ValueError):
        PRINT_DESIGNS[identifier].schema.model_validate(params)
