import json
import sys

from config_reader import load_config


print(json.dumps(load_config(sys.stdin.read()), ensure_ascii=False))
