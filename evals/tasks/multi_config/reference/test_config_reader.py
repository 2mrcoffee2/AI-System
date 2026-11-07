from config_reader import load_config


def test_defaults():
    assert load_config("{}") == {"host": "127.0.0.1", "port": 8000}
