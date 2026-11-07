import json
import subprocess
import sys


def test_csv_json():
    process = subprocess.run([sys.executable, "tool.py"], input='name,value\n"a,b",2\nc,3\n',
                             text=True, capture_output=True, check=True)
    assert json.loads(process.stdout) == [{"name": "a,b", "value": "2"}, {"name": "c", "value": "3"}]
