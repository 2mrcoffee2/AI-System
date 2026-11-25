"""Обёртка CadQuery, выполняемая исключительно внутри Docker."""

import runpy
import sys

script, output = sys.argv[1:3]
namespace = runpy.run_path(script, run_name="__main__")
result = namespace.get("result")
if result is None:
    raise ValueError("Скрипт CadQuery должен определить переменную result")
result.export(output)
