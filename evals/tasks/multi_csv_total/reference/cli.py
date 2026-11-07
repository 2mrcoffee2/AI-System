import csv
import json
import sys

from summary import totals


print(json.dumps(totals(csv.DictReader(sys.stdin)), sort_keys=True))
