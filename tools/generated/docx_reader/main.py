"""Чтение DOCX в песочнице."""
import json
from pathlib import Path
import sys

from docx import Document


try:
    request = json.load(sys.stdin)
    document = Document(Path(request["path"]))
    paragraphs = [item.text[:10_000] for item in document.paragraphs[:500] if item.text.strip()]
    print(json.dumps({"paragraphs": paragraphs}, ensure_ascii=False))
except Exception as error:
    print(json.dumps({"error": f"Не удалось прочитать DOCX: {error}"}, ensure_ascii=False))
