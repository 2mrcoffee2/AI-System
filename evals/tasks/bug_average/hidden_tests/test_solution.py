import pytest
from solution import average


def test_average():
    assert average([1, 2]) == 1.5
    with pytest.raises(ValueError):
        average([])
