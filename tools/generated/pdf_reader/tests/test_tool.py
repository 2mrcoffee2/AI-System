import json
import subprocess
import sys

from pypdf import PdfWriter


def test_pdf_reader(tmp_path):
    path = tmp_path / "sample.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    with path.open("wb") as output:
        writer.write(output)
    result = subprocess.run([sys.executable, "/tool/main.py"], input=json.dumps({"path": str(path)}),
                            text=True, capture_output=True, check=True)
    assert json.loads(result.stdout)["pages"] == [""]
