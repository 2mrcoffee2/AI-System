from parser import parse_line


def test_parse_line():
    assert parse_line("INFO: ok") == ("INFO", "ok")
