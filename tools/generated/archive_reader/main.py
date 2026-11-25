"""Чтение архива в песочнице без записи в рабочую папку."""
import json
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from py7zr.exceptions import Bad7zFile


def safe_name(name):
    path = PurePosixPath(name)
    return bool(name) and not path.is_absolute() and ".." not in path.parts and "\\" not in name


def add_entry(entries, name, data):
    if not safe_name(name):
        return
    entries.append({"path": name, "text": data[:1_000_000].decode("utf-8", "replace")})


def inspect(path):
    entries = []
    suffix = path.suffix.lower()
    if suffix == ".zip":
        with zipfile.ZipFile(path) as archive:
            for member in archive.infolist()[:200]:
                if not member.is_dir() and member.file_size <= 1_000_000 and safe_name(member.filename):
                    add_entry(entries, member.filename, archive.read(member))
    elif suffix in {".tar", ".gz", ".tgz", ".bz2", ".xz"}:
        with tarfile.open(path, "r:*") as archive:
            for member in archive.getmembers()[:200]:
                if member.isfile() and member.size <= 1_000_000 and safe_name(member.name):
                    source = archive.extractfile(member)
                    if source is not None:
                        add_entry(entries, member.name, source.read(1_000_001))
    elif suffix == ".7z":
        import py7zr

        with py7zr.SevenZipFile(path, "r") as archive:
            names = archive.getnames()
            if len(names) > 200 or any(not safe_name(name) for name in names):
                raise ValueError("Небезопасные имена или слишком много файлов в архиве")
            with tempfile.TemporaryDirectory() as directory:
                archive.extractall(path=directory)
                root = Path(directory).resolve()
                for name in names:
                    item = (root / name).resolve()
                    if item.is_file() and not item.is_symlink() and root in item.parents and item.stat().st_size <= 1_000_000:
                        add_entry(entries, name, item.read_bytes())
    else:
        raise ValueError("Поддерживаются zip, tar и 7z")
    return {"entries": entries}


try:
    request = json.load(sys.stdin)
    print(json.dumps(inspect(Path(request["path"])), ensure_ascii=False))
except (OSError, ValueError, KeyError, TypeError, EOFError, ImportError,
        tarfile.TarError, zipfile.BadZipFile, Bad7zFile) as error:
    print(json.dumps({"error": f"Не удалось прочитать архив: {error}"}, ensure_ascii=False))
