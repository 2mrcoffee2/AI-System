import json
import subprocess
import sys
from pathlib import Path

from parser import parse_line


def test_parser_and_cli():
    assert parse_line("INFO: hello") == ("INFO", "hello")
    assert parse_line("bad") is None
    output = subprocess.run([sys.executable, "cli.py"], input="INFO: a\nERROR: b\nINFO: c\n",
                            text=True, capture_output=True, check=True).stdout
    assert json.loads(output) == {"ERROR": 1, "INFO": 2}
    assert "cli.py" in Path("README.md").read_text()
