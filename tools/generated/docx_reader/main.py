"""Чтение DOCX в песочнице."""
import json
import sys
from pathlib import Path

from docx import Document
from docx.opc.exceptions import PackageNotFoundError

try:
    request = json.load(sys.stdin)
    document = Document(Path(request["path"]))
    paragraphs = [item.text[:10_000] for item in document.paragraphs[:500] if item.text.strip()]
    print(json.dumps({"paragraphs": paragraphs}, ensure_ascii=False))
except (OSError, ValueError, KeyError, TypeError, PackageNotFoundError) as error:
    print(json.dumps({"error": f"Не удалось прочитать DOCX: {error}"}, ensure_ascii=False))
