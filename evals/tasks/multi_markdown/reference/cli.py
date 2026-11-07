import json
import sys

from headings import headings


print(json.dumps(headings(sys.stdin.read()), ensure_ascii=False))
