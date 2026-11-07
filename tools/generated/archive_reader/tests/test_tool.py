import json
from pathlib import Path
import subprocess
import sys
import tarfile
import zipfile

import py7zr


def test_zip_and_damaged_archive(tmp_path):
    archive = tmp_path / "sample.zip"
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("contacts.txt", "ivan@example.com")
    good = subprocess.run([sys.executable, "/tool/main.py"], input=json.dumps({"path": str(archive)}),
                          text=True, capture_output=True, check=True)
    assert "ivan@example.com" in good.stdout
    bad_path = tmp_path / "bad.zip"
    bad_path.write_bytes(b"not a zip")
    bad = subprocess.run([sys.executable, "/tool/main.py"], input=json.dumps({"path": str(bad_path)}),
                         text=True, capture_output=True, check=True)
    assert "Не удалось прочитать архив" in bad.stdout


def test_tar_and_7z(tmp_path):
    source = tmp_path / "contact.txt"
    source.write_text("ana@example.com")
    tar_path = tmp_path / "sample.tar"
    with tarfile.open(tar_path, "w") as archive:
        archive.add(source, arcname="contact.txt")
    seven_path = tmp_path / "sample.7z"
    with py7zr.SevenZipFile(seven_path, "w") as archive:
        archive.write(source, arcname="contact.txt")
    for path in (tar_path, seven_path):
        result = subprocess.run([sys.executable, "/tool/main.py"],
                                input=json.dumps({"path": str(path)}), text=True,
                                capture_output=True, check=True)
        assert "ana@example.com" in result.stdout
