"""Записать настоящие выводы проверок для тестов таксономии провалов (T19.9).

Каждый случай — маленький проект, проверка идёт в песочнице agentos-sandbox:py
командой стека Python, вывод сохраняется в tests/data/failures/<класс>.txt.
Запуск (нужен Docker и собранный образ): python scripts/record_failure_logs.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agentos.core import stacks
from agentos.tools import DockerExecutor, Workspace

TEST = "from app import total\n\ndef test_total():\n    assert total([1, 2]) == 3\n"
CASES = {
    "assertion": {"app.py": "def total(values):\n    return sum(values) - 1\n", "test_app.py": TEST},
    "syntax": {"app.py": "def total(values)\n    return sum(values)\n", "test_app.py": TEST},
    "import": {"app.py": "import requestz\n\ndef total(values):\n    return sum(values)\n", "test_app.py": TEST},
    "name": {"app.py": "def total(values):\n    return summ(values)\n", "test_app.py": TEST},
    "attribute": {"app.py": "def total(values):\n    return values.summ()\n", "test_app.py": TEST},
    "type": {"app.py": "def total(values):\n    return sum(values, 1, 2)\n", "test_app.py": TEST},
    "no_tests": {"app.py": "def total(values):\n    return sum(values)\n"},
    "network": {"app.py": "import socket\n\ndef total(values):\n"
                "    socket.create_connection(('pypi.org', 443), 2)\n    return sum(values)\n", "test_app.py": TEST},
    "read_only": {"app.py": "def total(values):\n    open('/var/tmp/cache.txt', 'w').write('x')\n"
                  "    return sum(values)\n", "test_app.py": TEST},
}


def main() -> int:
    target = ROOT / "tests" / "data" / "failures"
    target.mkdir(parents=True, exist_ok=True)
    command = stacks.verify_command(stacks.require("python"), ROOT)
    for name, files in CASES.items():
        with tempfile.TemporaryDirectory(prefix="agentos-failure-") as directory:
            ws = Workspace(directory)
            for path, text in files.items():
                with ws.open_file(path, "w") as stream:
                    stream.write(text)
            result = DockerExecutor(ws, "agentos-sandbox:py").run(command, 120)
        text = f"код возврата: {result.exit_code}\n{result.stdout}{result.stderr}"
        # Временный путь проекта в логе не нужен и меняется от запуска к запуску.
        (target / f"{name}.txt").write_text(text.replace(directory, "/work"), encoding="utf-8", newline="\n")
        print(name, result.exit_code)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
