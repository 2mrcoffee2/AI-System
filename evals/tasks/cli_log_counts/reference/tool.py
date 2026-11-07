import json
import sys
from collections import Counter


counts = Counter()
for line in sys.stdin:
    if ":" in line:
        level = line.split(":", 1)[0].strip()
        counts[level] += 1
print(json.dumps(dict(sorted(counts.items()))))
