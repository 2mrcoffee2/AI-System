import ast
from pathlib import Path

from solution import celsius_to_fahrenheit, fahrenheit_to_celsius


def test_temperatures():
    assert celsius_to_fahrenheit(0) == 32
    assert celsius_to_fahrenheit(100) == 212
    assert fahrenheit_to_celsius(32) == 0
    assert fahrenheit_to_celsius(212) == 100


def test_no_temporary_assignments():
    tree = ast.parse(Path("solution.py").read_text())
    assert not any(isinstance(node, ast.Assign) for node in ast.walk(tree))
