"""Чтение PDF в песочнице."""
import json
from pathlib import Path
import sys

from pypdf import PdfReader


try:
    request = json.load(sys.stdin)
    reader = PdfReader(Path(request["path"]))
    pages = [(page.extract_text() or "")[:50_000] for page in reader.pages[:20]]
    print(json.dumps({"pages": pages}, ensure_ascii=False))
except Exception as error:
    print(json.dumps({"error": f"Не удалось прочитать PDF: {error}"}, ensure_ascii=False))
