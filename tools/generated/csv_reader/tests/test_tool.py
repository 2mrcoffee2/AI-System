import json
import subprocess
import sys


def test_csv_reader(tmp_path):
    path = tmp_path / "sample.csv"
    path.write_text('name,value\n"a,b",2\n')
    result = subprocess.run([sys.executable, "/tool/main.py"], input=json.dumps({"path": str(path)}),
                            text=True, capture_output=True, check=True)
    assert json.loads(result.stdout)["rows"] == [{"name": "a,b", "value": "2"}]
