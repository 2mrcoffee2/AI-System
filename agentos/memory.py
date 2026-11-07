"""Чанкинг кода и Markdown, поиск по эмбеддингам через sqlite-vec."""

from __future__ import annotations

import ast
from contextlib import contextmanager
from pathlib import Path
import sqlite3
import struct

import sqlite_vec


def chunk_python(source: str) -> list[tuple[int, int, str]]:
    """Разбить Python по верхнеуровневым функциям и классам."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    lines = source.splitlines()
    return [(node.lineno, node.end_lineno, "\n".join(lines[node.lineno - 1:node.end_lineno]))
            for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]


def chunk_markdown(source: str) -> list[tuple[int, int, str]]:
    """Разбить Markdown по заголовкам, сохранив номера строк."""
    lines = source.splitlines()
    starts = [i for i, line in enumerate(lines, 1) if line.startswith("# ") or line.startswith("## ")]
    if not starts:
        return [(1, len(lines), source)] if source.strip() else []
    if starts[0] > 1:
        starts.insert(0, 1)
    ends = starts[1:] + [len(lines) + 1]
    return [(start, end - 1, "\n".join(lines[start - 1:end - 1]))
            for start, end in zip(starts, ends)]


class VectorIndex:
    def __init__(self, db_path: str | Path, router):
        self.path = Path(db_path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.router = router
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS memory_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS memory_chunks(
                    id INTEGER PRIMARY KEY, path TEXT NOT NULL, start_line INTEGER NOT NULL,
                    end_line INTEGER NOT NULL, content TEXT NOT NULL);
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.enable_load_extension(True)
        sqlite_vec.load(db)
        db.enable_load_extension(False)
        try:
            with db:
                yield db
        finally:
            db.close()

    def _ensure_vectors(self, db, size: int) -> None:
        row = db.execute("SELECT value FROM memory_meta WHERE key='dimension'").fetchone()
        if row is None:
            db.execute(f"CREATE VIRTUAL TABLE memory_vectors USING vec0(embedding float[{size}])")
            db.execute("INSERT INTO memory_meta(key,value) VALUES('dimension',?)", (str(size),))
        elif int(row["value"]) != size:
            raise ValueError("Размерность эмбеддингов изменилась; нужен новый индекс")

    @staticmethod
    def _blob(vector: list[float]) -> bytes:
        return struct.pack(f"{len(vector)}f", *vector)

    def add(self, path: str, chunks: list[tuple[int, int, str]]) -> None:
        with self.connection() as db:
            old: dict[str, list[sqlite3.Row]] = {}
            for row in db.execute("SELECT * FROM memory_chunks WHERE path=?", (path,)):
                old.setdefault(row["content"], []).append(row)
            changed = []
            for start, end, content in chunks:
                available = old.get(content, [])
                if available:
                    row = available.pop()
                    db.execute("UPDATE memory_chunks SET start_line=?,end_line=? WHERE id=?",
                               (start, end, row["id"]))
                else:
                    changed.append((start, end, content))
            vectors = self.router.embed([item[2] for item in changed]) if changed else []
            if len(vectors) != len(changed):
                raise ValueError("Модель вернула не все эмбеддинги чанков")
            for rows in old.values():
                for row in rows:
                    db.execute("DELETE FROM memory_vectors WHERE rowid=?", (row["id"],))
                    db.execute("DELETE FROM memory_chunks WHERE id=?", (row["id"],))
            for (start, end, content), vector in zip(changed, vectors):
                self._ensure_vectors(db, len(vector))
                cursor = db.execute("INSERT INTO memory_chunks(path,start_line,end_line,content) VALUES(?,?,?,?)",
                                    (path, start, end, content))
                db.execute("INSERT INTO memory_vectors(rowid,embedding) VALUES(?,?)",
                           (cursor.lastrowid, self._blob(vector)))

    def search(self, query: str, limit: int = 5) -> list[dict]:
        vector = self.router.embed([query])[0]
        with self.connection() as db:
            if db.execute("SELECT 1 FROM memory_meta WHERE key='dimension'").fetchone() is None:
                return []
            rows = db.execute("""SELECT c.path,c.start_line,c.end_line,c.content,v.distance
                FROM (SELECT rowid,distance FROM memory_vectors
                      WHERE embedding MATCH ? ORDER BY distance LIMIT ?) AS v
                JOIN memory_chunks AS c ON c.id=v.rowid ORDER BY v.distance""",
                (self._blob(vector), limit)).fetchall()
            return [dict(row) for row in rows]
