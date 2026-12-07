"""Тесты разрешений и API-сервиса исследований (без запуска сервера и сети)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentos.core.state import Store
from agentos.panel.research_panel import PanelResearch
from agentos.studios.research.research_core import ResearchParams


def make_research(cfg, tmp_path, privacy="open"):
    store = Store(tmp_path / "state.sqlite")
    projects = {}
    if privacy is not None:
        projects["p1"] = {"id": "p1", "name": "Проект", "windows_path": "C:\\p",
                          "wsl_path": str(tmp_path), "privacy": privacy, "archived": 0}
    worker = SimpleNamespace(
        router=SimpleNamespace(cfg=cfg),
        projects=SimpleNamespace(show=lambda pid: projects.get(pid)),
        store=store,
        media=SimpleNamespace(event=lambda *a, **k: None),
    )
    return PanelResearch(worker)


def test_blockers_when_search_disabled(cfg, tmp_path):
    cfg.research.search_enabled = False
    research = make_research(cfg, tmp_path)
    reasons = research.blockers("p1", ResearchParams())
    assert any("поиск" in r for r in reasons)


def test_blockers_when_fetch_disabled_and_read_pages(cfg, tmp_path):
    cfg.research.fetch_enabled = False
    research = make_research(cfg, tmp_path)
    assert any("страниц" in r for r in research.blockers("p1", ResearchParams(read_pages=True)))
    # без чтения страниц получение страниц не нужно
    assert not any("страниц" in r for r in research.blockers("p1", ResearchParams(read_pages=False)))


def test_blockers_when_project_confidential(cfg, tmp_path):
    research = make_research(cfg, tmp_path, privacy="confidential")
    assert any("confidential" in r for r in research.blockers("p1", ResearchParams()))


def test_no_blockers_when_open_and_enabled(cfg, tmp_path):
    research = make_research(cfg, tmp_path, privacy="open")
    assert research.blockers("p1", ResearchParams()) == []


def test_unknown_depth_rejected(cfg, tmp_path):
    research = make_research(cfg, tmp_path)
    with pytest.raises(HTTPException) as exc:
        research.depth("nope")
    assert exc.value.status_code == 422


def test_unknown_role_rejected(cfg, tmp_path):
    research = make_research(cfg, tmp_path)
    with pytest.raises(HTTPException) as exc:
        research.role(ResearchParams(role="missing-role"))
    assert exc.value.status_code == 422


def test_permissions_snapshot(cfg, tmp_path):
    research = make_research(cfg, tmp_path, privacy="open")
    permissions = research.permissions("p1")
    assert permissions["search_enabled"] is True
    assert permissions["project_mode"] == "open"
