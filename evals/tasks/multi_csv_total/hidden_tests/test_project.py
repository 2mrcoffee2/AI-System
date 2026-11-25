import json
import subprocess
import sys
from pathlib import Path

from summary import totals


def test_totals_and_cli():
    assert totals([{"category": "a", "amount": "2"}, {"category": "a", "amount": "3"}]) == {"a": 5}
    output = subprocess.run([sys.executable, "cli.py"],
                            input="category,amount\na,2\nb,4\na,3\n",
                            text=True, capture_output=True, check=True).stdout
    assert json.loads(output) == {"a": 5, "b": 4}
    assert "cli.py" in Path("README.md").read_text()
