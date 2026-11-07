import json
import subprocess
import sys


def test_json_pretty():
    process = subprocess.run([sys.executable, "tool.py"], input='{"z":1,"a":"привет"}',
                             text=True, capture_output=True, check=True)
    assert process.stdout == '{\n  "a": "привет",\n  "z": 1\n}\n'
    assert json.loads(process.stdout) == {"a": "привет", "z": 1}
