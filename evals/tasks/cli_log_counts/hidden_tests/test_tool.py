import json
import subprocess
import sys


def test_log_counts():
    process = subprocess.run([sys.executable, "tool.py"], input="INFO: a\nERROR: b\nINFO: c\ninvalid\n",
                             text=True, capture_output=True, check=True)
    assert json.loads(process.stdout) == {"ERROR": 1, "INFO": 2}
