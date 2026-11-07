"""Чтение CSV в песочнице."""
import csv
import json
from pathlib import Path
import sys


try:
    request = json.load(sys.stdin)
    with Path(request["path"]).open(encoding="utf-8-sig", newline="") as source:
        rows = list(row for _, row in zip(range(1000), csv.DictReader(source)))
    print(json.dumps({"rows": rows}, ensure_ascii=False))
except Exception as error:
    print(json.dumps({"error": f"Не удалось прочитать CSV: {error}"}, ensure_ascii=False))
