import json
import subprocess
import sys

from openpyxl import Workbook


def test_xlsx_reader(tmp_path):
    path = tmp_path / "sample.xlsx"
    book = Workbook()
    book.active.append(["name", "value"])
    book.active.append(["a", 2])
    book.save(path)
    result = subprocess.run([sys.executable, "/tool/main.py"], input=json.dumps({"path": str(path)}),
                            text=True, capture_output=True, check=True)
    assert json.loads(result.stdout)["sheets"]["Sheet"][1] == ["a", 2]
