import json
import subprocess
import sys
from pathlib import Path

from headings import headings


def test_headings():
    sample = "# First\ntext\n## Second\n### Third\n"
    assert headings(sample) == ["First", "Second"]
    output = subprocess.run([sys.executable, "cli.py"], input=sample,
                            text=True, capture_output=True, check=True).stdout
    assert json.loads(output) == ["First", "Second"]
    assert "cli.py" in Path("README.md").read_text()
