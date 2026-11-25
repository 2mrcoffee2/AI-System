"""Файловые инструменты: чтение, запись, точечная правка, список, поиск, карта репозитория."""

from __future__ import annotations

import ast
import difflib
import fnmatch
import hashlib
import os
import re
from pathlib import Path

from pydantic import BaseModel, Field

from .base import Tool, ToolError, ToolRegistry
from .workspace import Workspace, is_ignored_dir

MAX_READ_BYTES = 2_000_000
MAX_SEARCH_FILE_BYTES = 1_000_000


# ---------- параметры ----------
class ReadFileArgs(BaseModel):
    path: str = Field(description="Путь к файлу относительно корня проекта")
    offset: int = Field(1, ge=1, description="С какой строки читать (нумерация с 1)")
    limit: int = Field(200, ge=1, le=2000, description="Сколько строк прочитать")


class WriteFileArgs(BaseModel):
    path: str = Field(description="Путь к файлу; недостающие папки будут созданы")
    content: str = Field(description="Полное содержимое файла")


class EditFileArgs(BaseModel):
    path: str = Field(description="Путь к существующему файлу")
    old: str = Field(description="Точный фрагмент для замены (с отступами). Должен встречаться в файле один раз")
    new: str = Field(description="На что заменить")
    replace_all: bool = Field(False, description="Заменить все вхождения")


class ListDirArgs(BaseModel):
    path: str = Field(".", description="Папка")
    max_depth: int = Field(2, ge=1, le=6, description="Глубина вложенности")


class SearchArgs(BaseModel):
    pattern: str = Field(description="Регулярное выражение")
    path: str = Field(".", description="Где искать (папка или файл)")
    glob: str = Field("*", description="Маска имён файлов, например *.py")
    ignore_case: bool = Field(False)
    max_results: int = Field(50, ge=1, le=300)


class RepoMapArgs(BaseModel):
    path: str = Field(".", description="Корень карты")
    max_chars: int = Field(6000, ge=500, le=40000, description="Бюджет размера карты")


# ---------- помощники ----------
def _looks_binary(p) -> bool:
    with open(p, "rb") as f:
        return b"\0" in f.read(8000)


def _iter_files(ws: Workspace, start):
    if start.is_file():
        yield start
        return
    for dirpath, dirnames, filenames in os.walk(start):
        dirnames[:] = sorted(d for d in dirnames if not is_ignored_dir(d) and not (Path(dirpath) / d).is_symlink())
        for name in sorted(filenames):
            try:
                yield ws.resolve((Path(dirpath) / name).relative_to(ws.root).as_posix())
            except ToolError:
                continue


def _whitespace_hint(text: str, old: str) -> str:
    norm = lambda s: re.sub(r"\s+", " ", s).strip()
    if norm(old) and norm(old) in norm(text):
        return ("Фрагмент найден, если не учитывать пробелы и переносы строк: проверьте отступы. "
                "Вызовите read_file и скопируйте фрагмент дословно.")
    first = next((ln.strip() for ln in old.splitlines() if ln.strip()), "")
    if first:
        for i, line in enumerate(text.splitlines(), 1):
            if first in line:
                return f"Первая строка фрагмента есть в строке {i}, но дальше текст отличается. Перечитайте участок через read_file."
    return "Такого текста в файле нет. Прочитайте файл через read_file и скопируйте фрагмент дословно."


def _signature(node: ast.AST) -> str:
    args = ast.unparse(node.args)  # type: ignore[attr-defined]
    ret = f" -> {ast.unparse(node.returns)}" if getattr(node, "returns", None) else ""  # type: ignore[attr-defined]
    return f"({args}){ret}"


def _doc(node: ast.AST) -> str:
    d = ast.get_docstring(node)  # type: ignore[arg-type]
    if not d:
        return ""
    first = d.strip().splitlines()[0].strip()
    return f"  # {first[:70]}"


def _py_outline(source: str) -> list[str] | None:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    out: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            bases = f"({', '.join(ast.unparse(b) for b in node.bases)})" if node.bases else ""
            out.append(f"  class {node.name}{bases}:{_doc(node)}")
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    kw = "async def" if isinstance(sub, ast.AsyncFunctionDef) else "def"
                    out.append(f"    {kw} {sub.name}{_signature(sub)}")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            kw = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
            out.append(f"  {kw} {node.name}{_signature(node)}{_doc(node)}")
    return out


# ---------- регистрация ----------
def register_fs_tools(reg: ToolRegistry, ws: Workspace) -> None:
    def read_file(a: ReadFileArgs) -> str:
        p = ws.resolve(a.path)
        if not p.is_file():
            raise ToolError(f"Файл не найден: {a.path}. Посмотрите структуру через list_dir.")
        with ws.open_file(a.path, "rb") as source:
            data = source.read(MAX_READ_BYTES + 1)
        if len(data) > MAX_READ_BYTES:
            raise ToolError(f"Файл больше {MAX_READ_BYTES // 1_000_000} МБ. Используйте search, чтобы найти нужное место.")
        if b"\0" in data[:8000]:
            raise ToolError("Файл бинарный, читать как текст нельзя.")
        lines = data.decode("utf-8", "replace").splitlines()
        total = len(lines)
        if total == 0:
            return f"{a.path}: пустой файл"
        if a.offset > total:
            raise ToolError(f"В файле {total} строк, а offset={a.offset}.")
        chunk = lines[a.offset - 1: a.offset - 1 + a.limit]
        end = a.offset - 1 + len(chunk)
        # T19.3: тот же фрагмент без изменений уже есть в диалоге — не пересылаем его снова.
        key = ("read_file", a.path, a.offset, a.limit)
        digest = hashlib.sha256(data).hexdigest()
        if reg.read_cache is not None:
            if reg.read_cache.get(key) == digest:
                return (f"{a.path} — строки {a.offset}-{end}: без изменений с прошлого чтения, содержимое уже "
                        "выше в диалоге. Файл не менялся; читайте другой фрагмент или правьте через edit_file.")
            reg.read_cache[key] = digest
        body = "\n".join(f"{i:>5}| {ln}" for i, ln in enumerate(chunk, a.offset))
        tail = f"\n… ещё {total - end} строк. Продолжить: offset={end + 1}" if end < total else ""
        return f"{a.path} — строки {a.offset}-{end} из {total}\n{body}{tail}"

    def write_file(a: WriteFileArgs) -> str:
        p = ws.resolve(a.path, writable=True)
        if p.is_dir():
            raise ToolError(f"'{a.path}' это папка.")
        existed = p.exists()
        if existed and p.is_file() and p.stat().st_size <= MAX_READ_BYTES:
            with ws.open_file(a.path) as source:
                if source.read() == a.content:
                    # T19.9: перезапись тем же текстом ничего не меняет и только тратит ход.
                    raise ToolError(f"{a.path} уже содержит ровно этот текст: изменений нет. Найдите причину "
                                    "ошибки в выводе проверки и измените нужный фрагмент через edit_file.")
        with ws.open_file(a.path, "w", create_parents=True) as target:
            target.write(a.content)
        n = a.content.count("\n") + (0 if a.content.endswith("\n") or not a.content else 1)
        return f"{'Перезаписан' if existed else 'Создан'} {a.path}: {n} строк, {len(a.content.encode('utf-8'))} байт"

    def edit_file(a: EditFileArgs) -> str:
        p = ws.resolve(a.path, writable=True)
        if not p.is_file():
            raise ToolError(f"Файл не найден: {a.path}. Чтобы создать новый файл, используйте write_file.")
        if not a.old:
            raise ToolError("Параметр old пуст. Укажите фрагмент, который нужно заменить.")
        if a.old == a.new:
            raise ToolError("old и new одинаковы: менять нечего.")
        with ws.open_file(a.path) as source:
            text = source.read()
        count = text.count(a.old)
        if count == 0:
            raise ToolError("Фрагмент old не найден в файле. " + _whitespace_hint(text, a.old))
        if count > 1 and not a.replace_all:
            lines, start = [], 0
            while (i := text.find(a.old, start)) != -1:
                lines.append(str(text.count("\n", 0, i) + 1))
                start = i + 1
            raise ToolError(
                f"Фрагмент встречается {count} раз (строки {', '.join(lines[:10])}). "
                "Добавьте окружающие строки, чтобы он стал уникальным, или укажите replace_all=true."
            )
        new_text = text.replace(a.old, a.new) if a.replace_all else text.replace(a.old, a.new, 1)
        with ws.open_file(a.path, "w") as target:
            target.write(new_text)
        diff = list(difflib.unified_diff(
            text.splitlines(), new_text.splitlines(), f"{a.path} (было)", f"{a.path} (стало)", lineterm="", n=2))
        shown = "\n".join(diff[:40]) + ("\n… (дифф обрезан)" if len(diff) > 40 else "")
        return f"Заменено вхождений: {count if a.replace_all else 1} в {a.path}\n{shown}"

    def list_dir(a: ListDirArgs) -> str:
        base = ws.resolve(a.path)
        if not base.is_dir():
            raise ToolError(f"Папка не найдена: {a.path}")
        lines: list[str] = []
        limit = 300

        def walk(relative, depth):
            if len(lines) >= limit:
                return
            for name, is_dir, size in sorted(ws.scan_dir(relative),
                                             key=lambda x: (not x[1], x[0].lower())):
                child = f"{relative}/{name}" if relative != "." else name
                try:
                    ws.resolve(child)
                except ToolError:
                    continue
                if is_dir and is_ignored_dir(name):
                    continue
                if len(lines) >= limit:
                    lines.append("… (список обрезан)")
                    return
                indent = "  " * (depth - 1)
                if is_dir:
                    lines.append(f"{indent}{name}/")
                    if depth < a.max_depth:
                        walk(child, depth + 1)
                else:
                    lines.append(f"{indent}{name}  ({size} Б)")

        walk(a.path, 1)
        listing = f"{ws.rel(base)}/\n" + ("\n".join(lines) if lines else "(пусто)")
        key = ("list_dir", a.path, a.max_depth)
        digest = hashlib.sha256(listing.encode("utf-8")).hexdigest()
        if reg.read_cache is not None:
            if reg.read_cache.get(key) == digest:
                return f"{ws.rel(base)}/: структура не менялась с прошлого просмотра (см. выше в диалоге)."
            reg.read_cache[key] = digest
        return listing

    def search(a: SearchArgs) -> str:
        try:
            rx = re.compile(a.pattern, re.IGNORECASE if a.ignore_case else 0)
        except re.error as e:
            raise ToolError(f"Некорректное регулярное выражение: {e}") from e
        base = ws.resolve(a.path)
        if not base.exists():
            raise ToolError(f"Путь не найден: {a.path}")
        hits: list[str] = []
        for f in _iter_files(ws, base):
            if not fnmatch.fnmatch(f.name, a.glob):
                continue
            try:
                with ws.open_file(ws.rel(f), "rb") as source:
                    data = source.read(MAX_SEARCH_FILE_BYTES + 1)
                if len(data) > MAX_SEARCH_FILE_BYTES or b"\0" in data[:8000]:
                    continue
                text = data.decode("utf-8", "replace")
            except (OSError, ToolError):
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if rx.search(line):
                    hits.append(f"{ws.rel(f)}:{i}: {line.strip()[:200]}")
                    if len(hits) >= a.max_results:
                        return "\n".join(hits) + f"\n… достигнут лимит {a.max_results} совпадений"
        return "\n".join(hits) if hits else "Совпадений нет."

    def repo_map(a: RepoMapArgs) -> str:
        base = ws.resolve(a.path)
        if not base.exists():
            raise ToolError(f"Путь не найден: {a.path}")
        out: list[str] = []
        used = 0
        files = list(_iter_files(ws, base))
        for idx, f in enumerate(files):
            rel = ws.rel(f)
            block = [rel]
            if f.suffix == ".py":
                try:
                    with ws.open_file(rel, "rb") as source:
                        data = source.read(500_001)
                    if len(data) <= 500_000:
                        outline = _py_outline(data.decode("utf-8", "replace"))
                        block = [rel] + (outline if outline is not None else ["  (синтаксическая ошибка)"])
                except (OSError, ToolError):
                    pass
            text = "\n".join(block)
            if used + len(text) > a.max_chars:
                out.append(f"… бюджет {a.max_chars} символов исчерпан, не показано файлов: {len(files) - idx}")
                break
            out.append(text)
            used += len(text) + 1
        return "\n".join(out) if out else "(проект пуст)"

    reg.register(Tool("read_file", "Прочитать файл с номерами строк. Для больших файлов используйте offset и limit.", ReadFileArgs, read_file))
    reg.register(Tool("write_file", "Создать файл или полностью перезаписать его. Для небольших правок существующего файла лучше edit_file.", WriteFileArgs, write_file, risky=True))
    reg.register(Tool("edit_file", "Точечно заменить фрагмент текста в существующем файле (фрагмент должен быть уникальным).", EditFileArgs, edit_file, risky=True))
    reg.register(Tool("list_dir", "Показать структуру папки.", ListDirArgs, list_dir))
    reg.register(Tool("search", "Найти текст по регулярному выражению в файлах проекта.", SearchArgs, search))
    reg.register(Tool("repo_map", "Компактная карта проекта: файлы и сигнатуры классов и функций Python. Используйте вместо чтения всех файлов.", RepoMapArgs, repo_map))
