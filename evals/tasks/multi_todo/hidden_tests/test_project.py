import json
import subprocess
import sys
from pathlib import Path

from todo import add_task


def test_todo():
    source = [{"title": "старое"}]
    assert add_task(source, "новое") == [{"title": "старое"}, {"title": "новое"}]
    assert source == [{"title": "старое"}]
    output = subprocess.run([sys.executable, "cli.py", "новое"], input='[{"title":"старое"}]',
                            text=True, capture_output=True, check=True).stdout
    assert json.loads(output) == [{"title": "старое"}, {"title": "новое"}]
    assert "cli.py" in Path("README.md").read_text()
