"""Чтение CSV в песочнице."""
import csv
import json
import sys
from pathlib import Path

try:
    request = json.load(sys.stdin)
    with Path(request["path"]).open(encoding="utf-8-sig", newline="") as source:
        rows = [row for _, row in zip(range(1000), csv.DictReader(source))]
    print(json.dumps({"rows": rows}, ensure_ascii=False))
except (OSError, ValueError, KeyError, TypeError, csv.Error) as error:
    print(json.dumps({"error": f"Не удалось прочитать CSV: {error}"}, ensure_ascii=False))
