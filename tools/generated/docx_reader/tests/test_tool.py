import json
import subprocess
import sys

from docx import Document


def test_docx_reader(tmp_path):
    path = tmp_path / "sample.docx"
    document = Document()
    document.add_paragraph("Привет")
    document.save(path)
    result = subprocess.run([sys.executable, "/tool/main.py"], input=json.dumps({"path": str(path)}),
                            text=True, capture_output=True, check=True)
    assert json.loads(result.stdout)["paragraphs"] == ["Привет"]
