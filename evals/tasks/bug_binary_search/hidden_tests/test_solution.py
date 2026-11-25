from solution import binary_search


def test_binary_search():
    assert binary_search([], 1) == -1
    assert binary_search([1], 1) == 0
    assert binary_search([1, 3, 5, 7], 7) == 3
    assert binary_search([1, 3, 5], 2) == -1
