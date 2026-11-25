import json


def load_config(text):
    return {"host": "127.0.0.1", "port": 8000, **json.loads(text)}
