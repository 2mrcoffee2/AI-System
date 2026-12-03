"""Режим файла в индексе git должен соответствовать наличию shebang (EXE001/EXE002).

Не зависит от прав на диске: читает режим и содержимое из `git ls-files --stage`
и `git show HEAD:<path>`, поэтому работает одинаково в WSL, на Windows-ФС без
исполняемых битов и в чистом клоне CI.
"""

import subprocess

import pytest

EXECUTABLE = "100755"
REGULAR = "100644"


def _tracked_files() -> list[tuple[str, str]]:
    """Вернуть (режим, путь) для всех файлов из индекса HEAD."""
    output = subprocess.run(
        ["git", "ls-files", "--stage"],
        cwd=".",
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    entries = []
    for line in output.splitlines():
        if not line.strip():
            continue
        meta, path = line.split("\t", 1)
        mode = meta.split()[0]
        entries.append((mode, path))
    return entries


def _has_shebang(path: str) -> bool:
    result = subprocess.run(
        ["git", "show", f"HEAD:{path}"],
        capture_output=True,
        check=True,
    )
    return result.stdout[:2] == b"#!"


@pytest.mark.parametrize("mode,path", _tracked_files(), ids=lambda v: v if isinstance(v, str) else "")
def test_file_mode_matches_shebang(mode, path):
    if mode not in (EXECUTABLE, REGULAR):
        pytest.skip(f"{path}: не обычный файл (режим {mode})")
    shebang = _has_shebang(path)
    if shebang and mode != EXECUTABLE:
        pytest.fail(f"{path}: есть shebang, но режим в индексе {mode} (ожидался {EXECUTABLE})")
    if mode == EXECUTABLE and not shebang:
        pytest.fail(f"{path}: режим в индексе {EXECUTABLE}, но нет shebang в первой строке")
