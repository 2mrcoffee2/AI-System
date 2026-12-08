"""Скрипты-данные должны оставаться синтаксически корректным Python.

`agentos/scripts_data/` не импортируется как модули пакета: эти файлы читаются
как текст (`agentos/resources.py:read_script`) и исполняются внутри Blender или
отдельного интерпретатора в Docker-песочнице. Из-за этого они не попадают ни в
проверку импортов, ни в обычные тесты, и синтаксическая ошибка в них всплыла бы
только во время сборки 3D в контейнере. Тест закрывает этот разрыв: compile()
каждого файла без его исполнения.
"""

import pytest

from agentos.resources import SCRIPTS_DIR

SCRIPTS = sorted(SCRIPTS_DIR.glob("*.py"))


def test_scripts_data_directory_is_not_empty():
    assert SCRIPTS, f"в {SCRIPTS_DIR} не найдено ни одного .py — проверьте упаковку"


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_script_data_compiles(script):
    """compile() без исполнения: ловит синтаксис, не запуская Blender и bpy."""
    source = script.read_text(encoding="utf-8")
    try:
        compile(source, str(script), "exec")
    except SyntaxError as error:
        pytest.fail(f"{script.name}: синтаксическая ошибка в строке {error.lineno}: {error.msg}")
