import ast
from pathlib import Path

from solution import final_price


def test_final_price():
    assert final_price(200, 25) == 150
    assert final_price(200, -1) == 200
    assert final_price(200, 110) == 0


def test_simplified_branches():
    tree = ast.parse(Path("solution.py").read_text())
    assert sum(isinstance(node, ast.If) for node in ast.walk(tree)) <= 1
