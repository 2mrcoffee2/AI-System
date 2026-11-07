import pytest

from agentos.forge import load_generated_tool


def make_tool(tmp_path, manifest):
    root = tmp_path / "sample_tool"
    (root / "tests").mkdir(parents=True)
    (root / "main.py").write_text("print('{}')")
    (root / "manifest.yaml").write_text(manifest)
    return root


def test_valid_generated_tool_manifest(tmp_path):
    root = make_tool(tmp_path, """name: sample_tool
version: 0.1.0
description: Пример
input_schema: {type: object}
output_schema: {type: object}
rights: {network: false, files: [data.txt]}
status: experimental
""")
    assert load_generated_tool(root).name == "sample_tool"


@pytest.mark.parametrize("field", [
    "output_schema: {}",
    "rights: {unknown: true}",
    "rights: {network: true}",
    "rights: {files: [../secret]}",
])
def test_invalid_generated_tool_manifest(tmp_path, field):
    base = """name: sample_tool
version: 0.1.0
description: Пример
input_schema: {type: object}
output_schema: {type: object}
"""
    with pytest.raises(ValueError):
        load_generated_tool(make_tool(tmp_path, base + field + "\n"))
