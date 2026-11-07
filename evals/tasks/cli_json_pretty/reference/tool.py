import json
import sys


print(json.dumps(json.load(sys.stdin), ensure_ascii=False, sort_keys=True, indent=2))
