"""Ядро вкладки «Исследования»: модель данных, хранилище, провайдеры и безопасность URL.

Хранилище работает через существующий `Store` (таблицы `research*` из `state.py`),
отдельного хранилища не создаёт. Содержимое страниц — недоверенные данные, а не
инструкции; доступ к сети идёт только через `SearchProvider`/`PageFetcher`, а в
боевом режиме — через `WebClient`, который уже проверяет SSRF, лимиты и разрешения.
"""

from __future__ import annotations

import ipaddress
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from ...agent.web_tools import SearchHit, WebBlocked, WebClient, WebPage
from ...core.state import Store

# Статусы исследования и источников (в стиле STATES из state.py).
RESEARCH_STATUSES = ("queued", "running", "completed", "failed", "cancelled")
SOURCE_STATUSES = ("read", "unavailable", "blocked", "timeout")
STEP_NAMES = ("decompose", "search", "select", "fetch", "extract", "report", "validate")


class ResearchBlocked(RuntimeError):
    """Исследование не может стартовать: разрешения, провайдер или лимиты."""


class ResearchParams(BaseModel):
    """Параметры исследования из формы. Лимиты источников берёт пресет глубины."""
    provider: str = "bing"
    language: str = "any"                 # any | ru | en
    recency: str = "any"                  # any | year | 6m | month
    max_sources: int | None = Field(default=None, ge=1)   # переопределяет пресет
    read_pages: bool = True               # читать полные страницы
    collect_table: bool = False           # собирать структурированную таблицу
    require_citations: bool = True        # требовать ссылку для каждого утверждения
    role: str | None = None               # роль/модель анализа (переопределяет конфиг)


@dataclass(frozen=True)
class ResearchSource:
    """Один найденный источник с исходом получения страницы."""
    url: str
    title: str = ""
    status: str = "read"                  # read | unavailable | blocked | timeout
    http_status: int | None = None
    content_hash: str | None = None
    excerpt: str = ""
    relevance: int | None = None
    fail_reason: str | None = None


@dataclass(frozen=True)
class ResearchClaim:
    """Утверждение отчёта, привязанное к источникам и цитате."""
    text: str
    quote: str = ""
    sources: tuple[int, ...] = ()          # номера источников (1-based)


class SearchProvider(Protocol):
    def search(self, query: str, limit: int) -> list[SearchHit]: ...


class PageFetcher(Protocol):
    def fetch(self, url: str) -> WebPage: ...


class WebSearchProvider:
    """Поиск через существующий WebClient (Bing RSS, с проверками)."""

    def __init__(self, client: WebClient):
        self.client = client

    def search(self, query: str, limit: int) -> list[SearchHit]:
        return self.client.search(query, limit)


class WebPageFetcher:
    """Получение страниц через существующий WebClient (SSRF, лимиты, content-type)."""

    def __init__(self, client: WebClient):
        self.client = client

    def fetch(self, url: str) -> WebPage:
        return self.client.fetch(url)


# ---------- безопасность URL (защита от SSRF) ----------

_BLOCKED_SCHEMES = {"file", "ftp", "data", "javascript", "vbscript", "about", "chrome"}


def public_domain(url: str) -> str:
    """Домен из URL; поднимает WebBlocked для недопустимых схем/хостов (SSRF)."""
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"}:
        raise WebBlocked("Поддерживаются только http/https")
    host = (parts.hostname or "").lower()
    if not host:
        raise WebBlocked("Адрес без хоста")
    if host == "localhost" or host.endswith((".localhost", ".local")) or host in {"0.0.0.0", "::"}:
        raise WebBlocked("Запрещён локальный адрес")
    if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", host) or (":" in host and not host.startswith("[")):
        ips = [host]
    else:
        return host
    for raw in ips:
        try:
            if not ipaddress.ip_address(raw.strip("[]")).is_global:
                raise WebBlocked("Запрещён приватный или локальный адрес")
        except ValueError as error:
            raise WebBlocked("Некорректный IP-адрес") from error
    return host


def normalize_text(text: str) -> str:
    """Свернуть пробелы и привести к нижнему регистру для сравнения цитат."""
    return re.sub(r"\s+", " ", text).strip().lower()


def claim_supported(quote: str, excerpt: str) -> bool:
    """Цитата должна присутствовать в сохранённой выдержке источника."""
    quote = normalize_text(quote)
    if not quote:
        return False
    return quote in normalize_text(excerpt)


class ResearchStore:
    """CRUD исследований поверх существующего SQLite `Store`."""

    def __init__(self, store: Store):
        self.store = store

    def now(self) -> str:
        return datetime.now(UTC).isoformat()

    def create(self, research_id: str, project_id: str | None, request: str, depth: str,
               params: dict, role: str, permissions: dict) -> None:
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO research(id,project_id,request,depth,params,status,role,permissions,stats,created) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (research_id, project_id, request, depth, json.dumps(params, ensure_ascii=False),
                 "queued", role, json.dumps(permissions, ensure_ascii=False), "{}", self.now()))

    def set_status(self, research_id: str, status: str) -> None:
        with self.store.connection() as db:
            if status == "running":
                db.execute("UPDATE research SET status='running',started=? WHERE id=?",
                           (self.now(), research_id))
            else:
                db.execute("UPDATE research SET status=?,finished=? WHERE id=?",
                           (status, self.now(), research_id))

    def set_stats(self, research_id: str, stats: dict) -> None:
        with self.store.connection() as db:
            db.execute("UPDATE research SET stats=? WHERE id=?", (json.dumps(stats, ensure_ascii=False), research_id))

    def reset(self, research_id: str) -> None:
        """Очистить промежуточные результаты перед (повторным) проходом конвейера."""
        with self.store.connection() as db:
            db.execute("DELETE FROM research_steps WHERE research_id=?", (research_id,))
            db.execute("DELETE FROM research_sources WHERE research_id=?", (research_id,))
            db.execute("DELETE FROM research_rows WHERE research_id=?", (research_id,))
            db.execute("DELETE FROM research_report WHERE research_id=?", (research_id,))

    def add_step(self, research_id: str, seq: int, name: str, status: str,
                 detail: str = "", started: str | None = None) -> None:
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO research_steps(research_id,seq,name,status,detail,started,finished) "
                "VALUES(?,?,?,?,?,?,?) ON CONFLICT(research_id,seq) DO UPDATE SET "
                "status=excluded.status,detail=excluded.detail,finished=excluded.finished",
                (research_id, seq, name, status, detail, started, self.now() if status != "running" else None))

    def add_source(self, research_id: str, source: ResearchSource) -> int:
        with self.store.connection() as db:
            cursor = db.execute(
                "INSERT INTO research_sources(research_id,url,domain,title,status,http_status,"
                "content_hash,excerpt,relevance,fail_reason,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (research_id, source.url, public_domain(source.url), source.title, source.status,
                 source.http_status, source.content_hash, source.excerpt, source.relevance,
                 source.fail_reason, self.now()))
            return int(cursor.lastrowid)

    def sources(self, research_id: str) -> list[dict]:
        with self.store.connection() as db:
            return [dict(row) for row in db.execute(
                "SELECT id,url,domain,title,status,http_status,content_hash,excerpt,relevance,"
                "fail_reason,fetched_at FROM research_sources WHERE research_id=? ORDER BY id",
                (research_id,))]

    def add_row(self, research_id: str, row_index: int, fields: dict, source_ids: list[int]) -> None:
        with self.store.connection() as db:
            db.execute("INSERT INTO research_rows(research_id,row_index,fields,source_ids) VALUES(?,?,?,?)",
                       (research_id, row_index, json.dumps(fields, ensure_ascii=False),
                        json.dumps(source_ids)))

    def rows(self, research_id: str) -> list[dict]:
        with self.store.connection() as db:
            return [{"row_index": row["row_index"], "fields": json.loads(row["fields"]),
                     "source_ids": json.loads(row["source_ids"])} for row in db.execute(
                "SELECT row_index,fields,source_ids FROM research_rows WHERE research_id=? ORDER BY row_index",
                (research_id,))]

    def save_report(self, research_id: str, version: int, markdown: str, claims: list[dict]) -> None:
        with self.store.connection() as db:
            db.execute("INSERT INTO research_report(research_id,version,markdown,claims,updated_at) "
                       "VALUES(?,?,?,?,?) ON CONFLICT(research_id) DO UPDATE SET "
                       "version=excluded.version,markdown=excluded.markdown,claims=excluded.claims,"
                       "updated_at=excluded.updated_at",
                       (research_id, version, markdown, json.dumps(claims, ensure_ascii=False), self.now()))

    def report(self, research_id: str) -> dict:
        with self.store.connection() as db:
            row = db.execute("SELECT version,markdown,claims,updated_at FROM research_report WHERE research_id=?",
                             (research_id,)).fetchone()
        if row is None:
            return {"version": 0, "markdown": "", "claims": [], "updated_at": None}
        return {"version": row["version"], "markdown": row["markdown"],
                "claims": json.loads(row["claims"]), "updated_at": row["updated_at"]}

    def get(self, research_id: str) -> dict:
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM research WHERE id=?", (research_id,)).fetchone()
        if row is None:
            raise KeyError(research_id)
        result = dict(row)
        result["params"] = json.loads(result["params"])
        result["permissions"] = json.loads(result["permissions"])
        result["stats"] = json.loads(result["stats"])
        return result

    def steps(self, research_id: str) -> list[dict]:
        with self.store.connection() as db:
            return [dict(row) for row in db.execute(
                "SELECT seq,name,status,detail,started,finished FROM research_steps "
                "WHERE research_id=? ORDER BY seq", (research_id,))]

    def list(self, project_id: str | None) -> list[dict]:
        with self.store.connection() as db:
            if project_id is None:
                rows = db.execute("SELECT * FROM research ORDER BY created DESC,id DESC").fetchall()
            else:
                rows = db.execute("SELECT * FROM research WHERE project_id=? ORDER BY created DESC,id DESC",
                                  (project_id,)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["params"] = json.loads(item["params"])
            item["stats"] = json.loads(item["stats"])
            result.append(item)
        return result

    def delete(self, research_id: str) -> None:
        with self.store.connection() as db:
            db.execute("DELETE FROM research WHERE id=?", (research_id,))
