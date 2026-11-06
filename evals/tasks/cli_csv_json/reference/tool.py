import csv
import json
import sys


print(json.dumps(list(csv.DictReader(sys.stdin)), ensure_ascii=False))
