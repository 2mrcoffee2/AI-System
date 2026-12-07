"""docs/MODULE_INDEX.md должен совпадать с тем, что генерирует build_module_index.py."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from build_module_index import INDEX, render


def test_module_index_matches_generated_content():
    assert INDEX.is_file(), "docs/MODULE_INDEX.md отсутствует — запустите scripts/build_module_index.py"
    current = INDEX.read_text(encoding="utf-8")
    assert current == render(), (
        "docs/MODULE_INDEX.md устарел по отношению к коду. "
        "Запустите: python scripts/build_module_index.py"
    )


def test_module_index_covers_every_top_level_module():
    from build_module_index import PACKAGE, discover

    discovered = {p.relative_to(ROOT).as_posix() for p in discover()}
    rows = INDEX.read_text(encoding="utf-8").splitlines()
    indexed = {line.split("|")[1].strip().strip("`") for line in rows if line.startswith("| `")}
    assert indexed == discovered
    assert (PACKAGE / "panel" / "panel.py").relative_to(ROOT).as_posix() in discovered
