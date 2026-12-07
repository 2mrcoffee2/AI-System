from pathlib import Path

import pytest
import yaml

from agentos.cli import main
from agentos.studios.scene import licenses


def entry(**overrides):
    return {"component": "пример", "version": "1", "spdx": "MIT", "source": "LICENSE",
                "commercial_ok": "yes", "verified": True, "checked_on": "2026-12-03", "notes": "локально"} | overrides


def test_registry_parsing(tmp_path):
    path = tmp_path / "registry.yaml"
    path.write_text(yaml.safe_dump({"components": [entry()]}))
    assert licenses.load_registry(path)[0].checked_on.isoformat() == "2026-12-03"
    path.write_text(yaml.safe_dump({"components": [entry(), entry()]}))
    with pytest.raises(ValueError, match="Повтор"):
        licenses.load_registry(path)
    path.write_text(yaml.safe_dump({"components": [entry(verified="true")]}))
    with pytest.raises(ValueError, match="verified"):
        licenses.load_registry(path)


@pytest.mark.parametrize(("fields", "commercial", "personal"), [
    ({}, True, True),
    ({"spdx": "GPL-3.0-only", "use": "external"}, True, True),
    ({"spdx": "AGPL-3.0-only"}, False, False),
    ({"spdx": "LGPL-2.1-only", "use": "dynamic"}, True, True),
    ({"spdx": "OFL-1.1", "use": "font"}, True, True),
    ({"spdx": "CC-BY-NC-4.0", "commercial_ok": "no"}, False, True),
    ({"spdx": "CC-BY-ND-4.0"}, False, False),
    ({"spdx": "LicenseRef-Community"}, False, False),
    ({"verified": False}, False, False),
])
def test_profiles(fields, commercial, personal):
    record = licenses.Component(**entry(**fields))
    assert (not licenses.violation(record, "commercial")) is commercial
    assert (not licenses.violation(record, "personal")) is personal


def test_check_cli(tmp_path, monkeypatch, capsys):
    path = tmp_path / "registry.yaml"
    path.write_text(yaml.safe_dump({"components": [entry()]}))
    monkeypatch.setattr(licenses, "registry_path", lambda: Path(path))
    assert main(["licenses", "check"]) == 0
    assert "commercial" in capsys.readouterr().out
    path.write_text(yaml.safe_dump({"components": [entry(verified=False)]}))
    assert main(["licenses", "check", "--profile", "personal"]) == 1
    output = capsys.readouterr().out
    assert "personal" in output and "пример" in output and "не подтверждена" in output
