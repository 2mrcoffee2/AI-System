import pytest
from solution import clamp


def test_clamp():
    assert clamp(-2, 0, 10) == 0
    assert clamp(12, 0, 10) == 10
    assert clamp(4, 0, 10) == 4
    with pytest.raises(ValueError):
        clamp(4, 10, 0)
