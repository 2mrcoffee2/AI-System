import json
import sys
from collections import Counter

from parser import parse_line


counts = Counter()
for line in sys.stdin:
    parsed = parse_line(line)
    if parsed:
        counts[parsed[0]] += 1
print(json.dumps(dict(sorted(counts.items()))))
