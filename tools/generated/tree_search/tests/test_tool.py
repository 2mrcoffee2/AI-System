import json
import subprocess
import sys


def test_tree_search(tmp_path):
    (tmp_path / "a.txt").write_text("hello\nivan@example.com\n")
    result = subprocess.run([sys.executable, "/tool/main.py"],
                            input=json.dumps({"path": str(tmp_path), "pattern": "@example\\.com"}),
                            text=True, capture_output=True, check=True)
    assert json.loads(result.stdout)["matches"][0]["line"] == 2
