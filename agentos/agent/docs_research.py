"""Изучение документации с локальным индексом и указанием источников."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from pydantic import BaseModel, Field

from ..core.memory import VectorIndex, chunk_markdown
from ..tools.base import Tool, ToolRegistry
from .web_tools import WebBlocked, WebClient


class StudyLibraryArgs(BaseModel):
    library: str = Field(min_length=1, max_length=120, description="Название библиотеки")
    pages: int = Field(default=3, ge=1, le=5)


class FindDocsArgs(BaseModel):
    query: str = Field(min_length=1, max_length=500, description="Что найти в изученной документации")
    limit: int = Field(default=5, ge=1, le=10)


def _bounded_chunks(markdown: str) -> list[tuple[int, int, str]]:
    """Ограничить длину и число чанков перед эмбеддингом."""
    chunks = []
    for start, _, section in chunk_markdown(markdown[:100_000]):
        line = start
        block = ""
        for text in section.splitlines(keepends=True):
            if len(block) + len(text) > 3500 and block:
                chunks.append((line - block.count("\n"), line, block.strip()))
                block = ""
            while len(text) > 3500:
                chunks.append((line, line, text[:3500]))
                text = text[3500:]
            block += text
            line += text.count("\n")
        if block.strip():
            chunks.append((line - block.count("\n"), line, block.strip()))
        if len(chunks) >= 12:
            break
    return chunks[:12]


class DocsResearch:
    def __init__(self, path: str | Path, router, web: WebClient):
        self.path = Path(path).expanduser().resolve()
        self.index = VectorIndex(self.path, router)
        self.web = web
        with sqlite3.connect(self.path) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS docs_sources(
                path TEXT PRIMARY KEY, url TEXT NOT NULL, fetched_at TEXT NOT NULL,
                title TEXT NOT NULL, markdown TEXT NOT NULL DEFAULT '',
                chunks INTEGER NOT NULL DEFAULT 0,
                requested_url TEXT NOT NULL DEFAULT '')""")
            columns = {row[1] for row in db.execute("PRAGMA table_info(docs_sources)")}
            if "markdown" not in columns:
                db.execute("ALTER TABLE docs_sources ADD COLUMN markdown TEXT NOT NULL DEFAULT ''")
            if "chunks" not in columns:
                db.execute("ALTER TABLE docs_sources ADD COLUMN chunks INTEGER NOT NULL DEFAULT 0")
            if "requested_url" not in columns:
                db.execute("ALTER TABLE docs_sources ADD COLUMN requested_url TEXT NOT NULL DEFAULT ''")

    def study(self, library: str, pages: int = 3) -> list[dict]:
        """Найти страницы, загрузить и проиндексировать читаемые фрагменты."""
        hits = self.web.search(f"{library} official documentation", limit=min(pages * 2, 10))
        saved = []
        for hit in hits:
            if len(saved) >= pages:
                break
            with sqlite3.connect(self.path) as db:
                db.row_factory = sqlite3.Row
                cached = db.execute("""SELECT url,fetched_at,title,chunks FROM docs_sources
                    WHERE url=? OR requested_url=?""", (hit.url, hit.url)).fetchone()
            if cached is not None:
                saved.append({**dict(cached), "cached": True})
                continue
            try:
                page = self.web.fetch(hit.url)
            except WebBlocked as error:
                if "не подтверждён" in str(error):
                    raise
                continue
            chunks = _bounded_chunks(page.markdown)
            if not chunks:
                continue
            path = "docs/" + hashlib.sha256(page.url.encode("utf-8")).hexdigest() + ".md"
            self.index.add(path, chunks)
            with sqlite3.connect(self.path) as db:
                db.execute("""INSERT INTO docs_sources(path,url,fetched_at,title,markdown,chunks,requested_url)
                    VALUES(?,?,?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET
                    url=excluded.url,fetched_at=excluded.fetched_at,title=excluded.title,
                    markdown=excluded.markdown,chunks=excluded.chunks,
                    requested_url=excluded.requested_url""",
                           (path, page.url, page.fetched_at, hit.title, page.markdown, len(chunks), hit.url))
            saved.append({"title": hit.title, "url": page.url, "fetched_at": page.fetched_at,
                          "chunks": len(chunks), "cached": False})
        return saved

    def find(self, query: str, limit: int = 5) -> list[dict]:
        matches = self.index.search(query, limit)
        with sqlite3.connect(self.path) as db:
            db.row_factory = sqlite3.Row
            sources = {row["path"]: dict(row) for row in db.execute(
                "SELECT path,url,fetched_at,title FROM docs_sources")}
        return [{**match, **sources.get(match["path"], {})} for match in matches]


def register_docs_tools(registry: ToolRegistry, research: DocsResearch) -> None:
    """Открыть агенту изучение библиотеки и поиск в уже загруженных страницах."""
    def study(args: StudyLibraryArgs) -> str:
        pages = research.study(args.library, args.pages)
        if not pages:
            return "Документация не найдена или страницы не удалось загрузить. Уточните название."
        return json.dumps(pages, ensure_ascii=False)

    def find(args: FindDocsArgs) -> str:
        return json.dumps(research.find(args.query, args.limit), ensure_ascii=False)

    registry.register(Tool("study_library", "Найти и проиндексировать документацию библиотеки.",
                           StudyLibraryArgs, study, risky=True))
    registry.register(Tool("find_docs", "Найти сведения в изученной документации с источником и датой.",
                           FindDocsArgs, find))
