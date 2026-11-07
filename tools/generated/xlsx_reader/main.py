"""Чтение XLSX в песочнице."""
import json
from pathlib import Path
import sys

from openpyxl import load_workbook


try:
    request = json.load(sys.stdin)
    book = load_workbook(Path(request["path"]), read_only=True, data_only=True)
    sheets = {}
    for sheet in book.worksheets[:20]:
        rows = []
        for row in sheet.iter_rows(max_row=100, values_only=True):
            rows.append([value if isinstance(value, (str, int, float, bool, type(None))) else str(value)
                         for value in row])
        sheets[sheet.title] = rows
    book.close()
    print(json.dumps({"sheets": sheets}, ensure_ascii=False))
except Exception as error:
    print(json.dumps({"error": f"Не удалось прочитать XLSX: {error}"}, ensure_ascii=False))
