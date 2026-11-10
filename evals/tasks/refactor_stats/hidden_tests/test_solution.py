import ast
from pathlib import Path

from solution import summarize


def test_summarize():
    assert summarize([]) == {"min": None, "max": None, "sum": 0}
    assert summarize([2, -1, 5]) == {"min": -1, "max": 5, "sum": 6}


def test_one_loop():
    tree = ast.parse(Path("solution.py").read_text())
    assert sum(isinstance(node, ast.For) for node in ast.walk(tree)) <= 1
