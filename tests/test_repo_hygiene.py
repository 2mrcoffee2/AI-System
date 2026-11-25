"""Проверка режимов файлов в git-индексе."""

import subprocess
from pathlib import Path

import pytest


def test_tracked_files_have_expected_executable_modes():
    """Обычные исходники и документы не должны иметь режим 100755."""
    try:
        subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("проверка режимов git пропущена: запуск вне git-репозитория")

    result = subprocess.run(
        ["git", "ls-files", "-s"], capture_output=True, text=True, check=True
    )
    violations = []
    for line in result.stdout.splitlines():
        mode, _object_id, _stage, path = line.split(maxsplit=3)
        if mode != "100755":
            continue
        file_path = Path(path)
        if file_path.suffix == ".py":
            try:
                with file_path.open("rb") as source:
                    has_shebang = source.readline().startswith(b"#!")
            except OSError:
                has_shebang = False
            if not has_shebang:
                violations.append(f"{path}: исполняемый Python-файл без shebang")
        elif file_path.suffix.lower() in {".md", ".yaml", ".yml", ".json", ".js", ".css", ".html"}:
            violations.append(f"{path}: документ или веб-файл исполняемый")

    assert not violations, "\n".join(violations)