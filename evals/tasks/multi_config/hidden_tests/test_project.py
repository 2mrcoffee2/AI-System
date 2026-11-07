import json
import subprocess
import sys
from pathlib import Path

from config_reader import load_config


def test_config():
    assert load_config('{}') == {"host": "127.0.0.1", "port": 8000}
    output = subprocess.run([sys.executable, "cli.py"], input='{"port":9000,"debug":true}',
                            text=True, capture_output=True, check=True).stdout
    assert json.loads(output) == {"host": "127.0.0.1", "port": 9000, "debug": True}
    assert "cli.py" in Path("README.md").read_text()
