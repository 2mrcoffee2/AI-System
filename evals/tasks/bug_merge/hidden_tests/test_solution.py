from solution import merge


def test_merge():
    left = {"a": 1, "b": 2}
    right = {"b": 3, "c": 4}
    assert merge(left, right) == {"a": 1, "b": 3, "c": 4}
    assert left == {"a": 1, "b": 2}
