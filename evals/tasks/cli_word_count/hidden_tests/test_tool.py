import json
import subprocess
import sys


def test_word_count():
    for data, expected in [("", {"lines": 0, "words": 0}),
                           ("one two\nthree\n", {"lines": 2, "words": 3})]:
        process = subprocess.run([sys.executable, "tool.py"], input=data,
                                 text=True, capture_output=True, check=True)
        assert json.loads(process.stdout) == expected
