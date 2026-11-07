import json
import sys

from todo import add_task


print(json.dumps(add_task(json.load(sys.stdin), sys.argv[1]), ensure_ascii=False))
