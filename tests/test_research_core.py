"""Unit-тесты ядра исследований: безопасность URL, извлечение, проверка ссылок, хранилище."""

from __future__ import annotations

import pytest

from agentos.agent.web_tools import WebBlocked
from agentos.core.state import Store
from agentos.studios.research.research_core import (
    ResearchSource,
    ResearchStore,
    claim_supported,
    normalize_text,
    public_domain,
)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "state.sqlite")


@pytest.fixture
def research(store):
    return ResearchStore(store)


# ---------- безопасность URL (SSRF) ----------

@pytest.mark.parametrize("url", [
    "http://localhost/x",
    "http://localhost:8080/x",
    "http://127.0.0.1/x",
    "http://[::1]/x",
    "http://10.0.0.1/x",
    "http://172.16.0.1/x",
    "http://192.168.1.1/x",
    "http://169.254.169.254/latest/meta-data",
    "file:///etc/passwd",
    "ftp://example.com/x",
    "javascript:alert(1)",
    "http://foo.local/x",
    "http://0.0.0.0/x",
])
def test_public_domain_blocks(url):
    with pytest.raises(WebBlocked):
        public_domain(url)


@pytest.mark.parametrize("url", [
    "https://example.com/x",
    "http://example.org/path?q=1",
])
def test_public_domain_allows_public(url):
    assert public_domain(url) == "example.com" if "example.com" in url else "example.org"


# ---------- нормализация и проверка цитат ----------

def test_claim_supported_normalizes_whitespace():
    assert claim_supported("  Hello   World ", "prefix hello world suffix")


def test_claim_supported_rejects_absent_quote():
    assert not claim_supported("absent quote", "some other text")


def test_claim_supported_rejects_empty_quote():
    assert not claim_supported("", "anything")


def test_normalize_text():
    assert normalize_text(" A\tB\n C ") == "a b c"


# ---------- хранилище ----------

def test_store_roundtrip(research):
    research.create("r1", None, "запрос", "fast", {"provider": "bing"}, "heavy",
                    {"search_enabled": True})
    research.set_status("r1", "running")
    research.add_step("r1", 1, "decompose", "running", "detail", started=research.now())
    research.add_step("r1", 1, "decompose", "done", "3 фраз")
    source = ResearchSource(url="https://example.com/a", title="A", status="read",
                            content_hash="abc", excerpt="текст источника")
    research.add_source("r1", source)
    research.add_source("r1", ResearchSource(url="https://example.com/b", title="B",
                                             status="blocked", fail_reason="403 Forbidden"))
    research.add_row("r1", 0, {"columns": ["c"], "cells": ["v"]}, [1])
    research.save_report("r1", 1, "# Отчёт", [{"text": "t", "quote": "q", "sources": [1]}])

    got = research.get("r1")
    assert got["status"] == "running"
    assert got["depth"] == "fast"
    assert [s["status"] for s in research.sources("r1")] == ["read", "blocked"]
    assert research.rows("r1")[0]["source_ids"] == [1]
    assert research.report("r1")["markdown"] == "# Отчёт"
    assert len(research.steps("r1")) == 1
    assert research.steps("r1")[0]["status"] == "done"


def test_store_reset_clears_intermediates(research):
    research.create("r1", None, "запрос", "fast", {}, "heavy", {})
    research.add_source("r1", ResearchSource(url="https://example.com/a", title="A"))
    research.save_report("r1", 1, "# x", [])
    research.reset("r1")
    assert research.sources("r1") == []
    assert research.report("r1")["markdown"] == ""


def test_store_list_by_project(research):
    research.create("r1", "p1", "запрос", "fast", {}, "heavy", {})
    research.create("r2", "p2", "запрос", "fast", {}, "heavy", {})
    assert [r["id"] for r in research.list("p1")] == ["r1"]
    assert len(research.list(None)) == 2
