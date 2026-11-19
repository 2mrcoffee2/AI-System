"""T19.9: таксономия провалов проверки и короткая сводка ошибки для модели.

Описание классов — docs/FAILURE_TAXONOMY.md. Классификатор смотрит только на текст
вывода (без исполнения), порядок правил важен: сначала внешние причины (тайм-аут,
память, сеть, только чтение), затем ошибки кода от грубых к тонким.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class FailureKind:
    name: str
    title: str
    hint: str
    pattern: re.Pattern


def _rx(text: str) -> re.Pattern:
    return re.compile(text, re.MULTILINE)


KINDS = (
    FailureKind("timeout", "тайм-аут", "команда не уложилась во время: ищите бесконечный цикл, ожидание ввода "
                "или сеть; ускорьте тест, не увеличивайте тайм-аут", _rx(r"ТАЙМ-АУТ|Timeout|timed out")),
    FailureKind("memory", "нехватка памяти", "уменьшите объём данных в тесте и не держите всё в памяти",
                _rx(r"MemoryError|Killed\s*$|код возврата: 137|OOMKilled")),
    FailureKind("network", "нет сети в песочнице", "сети нет и не будет: уберите загрузки из кода и тестов, "
                "подставьте данные или зависимость через request_dependency",
                _rx(r"Temporary failure in name resolution|Network is unreachable|getaddrinfo|"
                    r"Name or service not known|ENOTFOUND|EAI_AGAIN")),
    FailureKind("read_only", "запись в каталог только для чтения", "пишите временные файлы в /tmp, а файлы "
                "проекта — инструментами write_file и edit_file", _rx(r"Read-only file system|EROFS")),
    FailureKind("syntax", "синтаксическая ошибка", "откройте указанную строку и исправьте синтаксис; "
                "часто это пропущенное двоеточие, скобка или отступ",
                _rx(r"\b(SyntaxError|IndentationError|TabError)\b|error CS10\d\d\b|SyntaxError:")),
    FailureKind("import", "модуль не найден", "проверьте имя и путь модуля; сторонний пакет запросите через "
                "request_dependency, свой — создайте или поправьте импорт",
                _rx(r"\b(ModuleNotFoundError|ImportError)\b|No module named|Cannot find module|"
                    r"error CS0246\b|unresolved import")),
    FailureKind("name", "неизвестное имя", "имя не определено: опечатка, забытый импорт или переменная "
                "вне области видимости", _rx(r"\bNameError\b|F821 |is not defined|error CS0103\b")),
    FailureKind("attribute", "нет такого атрибута", "у объекта нет этого метода или поля: сверьте API, "
                "не придумывайте методы", _rx(r"\bAttributeError\b|error CS1061\b|has no attribute")),
    FailureKind("type", "ошибка типов или аргументов", "сверьте число и типы аргументов вызова с объявлением",
                _rx(r"\bTypeError\b|error CS(0029|1503|7036)\b|mismatched types")),
    FailureKind("no_tests", "тесты не найдены", "добавьте тесты (test_*.py с функциями test_…) и проверьте, "
                "что они собираются", _rx(r"no tests ran|collected 0 items|Нужен хотя бы один тест|"
                                          r"No test is available")),
    FailureKind("assertion", "тест не прошёл (проверка утверждения)", "сравните ожидаемое и полученное в "
                "строке assert и исправьте код, а не тест, если тест верно выражает требование",
                _rx(r"\bAssertionError\b|^E\s+assert |Assert\.\w+\(\) Failure|expected .* to (be|equal)|"
                    r"^FAILED ")),
    FailureKind("compile", "ошибка компиляции", "исправьте первую ошибку компилятора: следующие часто её "
                "следствие", _rx(r"error CS\d{4}|error\[E\d{4}\]|: error:|error TS\d+")),
    FailureKind("lint", "замечания линтера", "исправьте каждое замечание в указанной строке; поведение кода "
                "не меняйте", _rx(r"^\S+:\d+:\d+: [A-Z]+\d+ ")),
)
UNKNOWN = FailureKind("unknown", "неизвестная ошибка", "прочитайте конец вывода и исправьте первую причину",
                      _rx(r"$^"))

PYTEST_KEEP = _rx(r"^(FAILED|ERROR) |^E\s{2,}|^\S+\.py:\d+: \w+|^\s*File \".*\", line \d+|"
                  r"^\S+Error: |^\S+:\d+:\d+: [A-Z]+\d+ |^\d+ (failed|passed|error)|=+ .*(failed|passed|error).* =+$")


def classify(output: str, *, timed_out: bool = False) -> FailureKind:
    """Класс провала по тексту вывода."""
    if timed_out:
        return KINDS[0]
    for kind in KINDS:
        if kind.pattern.search(output):
            return kind
    return UNKNOWN


def summarize(output: str, limit: int = 2000) -> str:
    """Короткая сводка вывода: упавшие тесты, строки E, места ошибок, замечания линтера, итог."""
    kept: list[str] = []
    seen: set[str] = set()
    lines = output.splitlines()
    for index, line in enumerate(lines):
        if not PYTEST_KEEP.search(line):
            continue
        text = line.rstrip()
        if text.lstrip().startswith("File \"") and index + 1 < len(lines):
            text += "\n    " + lines[index + 1].strip()  # строка кода под ссылкой на файл
        if text in seen:
            continue
        seen.add(text)
        kept.append(text)
    if not kept:
        tail = output.strip()[-1500:]
        return tail or "(вывода нет)"
    summary = "\n".join(kept)
    if len(summary) > limit:
        summary = summary[:limit].rsplit("\n", 1)[0] + f"\n… (ещё {len(kept)} строк сводки обрезано)"
    return summary


def feedback(output: str, *, timed_out: bool = False, summary: str | None = None) -> str:
    """Текст для модели: класс провала, что обычно помогает, короткая сводка."""
    kind = classify(output, timed_out=timed_out)
    return (f"Тип ошибки: {kind.title} [{kind.name}]. Что обычно помогает: {kind.hint}.\n"
            + (summary if summary is not None else summarize(output)))
