"""Ограниченный поиск по дереву файлов в песочнице."""
import json
import re
import sys
from pathlib import Path

try:
    request = json.load(sys.stdin)
    root = Path(request["path"])
    expression = re.compile(request["pattern"])
    files = root.rglob("*") if root.is_dir() else [root]
    matches = []
    scanned = 0
    for path in files:
        if scanned >= 5000 or len(matches) >= 100:
            break
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 1_000_000:
            continue
        scanned += 1
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if expression.search(line):
                matches.append({"path": str(path), "line": number, "text": line[:300]})
                if len(matches) >= 100:
                    break
    print(json.dumps({"matches": matches, "scanned": scanned}, ensure_ascii=False))
except (OSError, ValueError, KeyError, TypeError, re.error) as error:
    print(json.dumps({"error": f"Не удалось выполнить поиск: {error}"}, ensure_ascii=False))
