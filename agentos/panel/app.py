"""Сборка приложения панели: статика, страница, подключение роутеров.

Выделено из panel.py (P5): воркер — в `worker.py`, схемы запросов — в
`schemas.py`, маршруты задач и проектов — в `routes_tasks.py`.
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import hmac
import os
import re
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    Response,
)

from ..core.paths import (
    ProjectPathMissing,
)
from ..projects.project import ProjectRegistry
from .panel_history import history_routes
from .panel_media import media_routes
from .panel_system import system_routes
from .panel_video import video_routes
from .project_admin import ProjectAdmin
from .research_panel import research_routes
from .routes_tasks import register_task_routes
from .worker import PanelWorker

STATIC_DIR = Path(__file__).with_name("static")
STATIC_TYPES = {"css": "text/css; charset=utf-8", "js": "text/javascript; charset=utf-8",
                "txt": "text/plain; charset=utf-8", "woff2": "font/woff2"}
STATIC_NAME = re.compile(r"(?:vendor/)?[a-z0-9][a-z0-9_-]*(?:\.[a-z0-9_-]+)*\.(css|js|txt|woff2)")
# Страница не загружает ничего внешнего; встроенные скрипты и стили запрещены.
# MP4 приходит запросом с токеном и показывается из Blob.
PAGE_POLICY = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob:; "
               "media-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
               "form-action 'none'; frame-ancestors 'none'")



GZIP_MIN_BYTES = 1024
_STATIC_CACHE: dict[str, tuple[tuple[int, int], str, bytes, bytes]] = {}


def _static_entry(path: Path) -> tuple[str, bytes, bytes]:
    """Содержимое, ETag и gzip файла панели; пересчёт только при смене размера или mtime."""
    stat = path.stat()
    key = (stat.st_mtime_ns, stat.st_size)
    cached = _STATIC_CACHE.get(str(path))
    if cached is None or cached[0] != key:
        raw = path.read_bytes()
        etag = '"' + hashlib.sha256(raw).hexdigest()[:32] + '"'
        cached = (key, etag, raw, gzip.compress(raw, 6, mtime=0))
        _STATIC_CACHE[str(path)] = cached
    return cached[1], cached[2], cached[3]


def static_response(request: Request, path: Path, media_type: str, headers: dict[str, str], entry=None) -> Response:
    """T19.6: ETag и If-None-Match (304) плюс gzip, если клиент его принимает. Cache-Control: no-cache
    остаётся: браузер каждый раз сверяется с сервером, но тело получает только после изменения файла."""
    etag, raw, packed = entry or _static_entry(path)
    headers = {**headers, "ETag": etag, "Vary": "Accept-Encoding"}
    if etag in {item.strip() for item in request.headers.get("if-none-match", "").split(",")}:
        return Response(status_code=304, headers=headers)
    accepts = "gzip" in request.headers.get("accept-encoding", "").lower()
    if accepts and len(raw) >= GZIP_MIN_BYTES:
        return Response(packed, media_type=media_type, headers={**headers, "Content-Encoding": "gzip"})
    return Response(raw, media_type=media_type, headers=headers)


def create_app(router, data_dir: str | Path, token: str | None = None,
               allowed_hosts: tuple[str, ...] = ("127.0.0.1", "localhost"),
               image_providers=None) -> FastAPI:
    """Создать API, доступный только с токеном владельца."""
    secret = token or os.environ.get("AGENTOS_PANEL_TOKEN", "")
    if not secret:
        raise ValueError("Задайте AGENTOS_PANEL_TOKEN в .env")
    worker = PanelWorker(router, Path(data_dir).expanduser().resolve(), image_providers)
    projects = ProjectRegistry(worker.store, worker.data_dir, router.cfg)
    administration = ProjectAdmin(projects)
    assets = {}
    page_path = Path(__file__).parent / "panel.html"

    @asynccontextmanager
    async def lifespan(_app):
        assets.clear()
        # Статика закреплена за процессом, который зарегистрировал маршруты API.
        assets[page_path] = _static_entry(page_path)
        for path in STATIC_DIR.rglob("*"):
            if STATIC_NAME.fullmatch(path.relative_to(STATIC_DIR).as_posix()) and path.is_file() and not path.is_symlink():
                assets[path] = _static_entry(path)
        worker.start()
        telegram_thread = None
        if router.cfg.telegram.enabled and router.cfg.telegram.polling and os.getenv("TELEGRAM_BOT_TOKEN"):
            from ..integrations.telegram_bot import TelegramBot

            telegram_thread = threading.Thread(target=TelegramBot(worker).poll_loop, daemon=True)
            telegram_thread.start()
        try:
            yield
        finally:
            worker.stop()
            if telegram_thread:
                await asyncio.to_thread(telegram_thread.join, 11)

    app = FastAPI(title="Agent-OS", lifespan=lifespan)
    app.state.worker = worker

    @app.exception_handler(ProjectPathMissing)
    async def project_path_missing(_request: Request, error: ProjectPathMissing):
        return JSONResponse({"code": error.code, "detail": error.detail}, status_code=404)

    @app.middleware("http")
    async def local_origin(request: Request, call_next):
        host = request.headers.get("host", "").casefold()
        valid_host = any(re.fullmatch(re.escape(name) + r"(?::[0-9]{1,5})?", host)
                         for name in allowed_hosts)
        if not valid_host:
            return JSONResponse({"detail": "Недопустимый Host"}, status_code=400)
        origin = request.headers.get("origin")
        if origin:
            parsed = urlsplit(origin)
            if parsed.scheme != "http" or parsed.netloc.casefold() != host or parsed.path:
                return JSONResponse({"detail": "Чужой Origin"}, status_code=403)
        return await call_next(request)

    def authorize(authorization: str | None = Header(default=None)) -> None:
        value = authorization or ""
        if not value.startswith("Bearer ") or not hmac.compare_digest(value[7:], secret):
            raise HTTPException(401, "Нужен токен панели")

    from .activity import routes as activity_routes

    app.include_router(activity_routes(worker, authorize))
    app.include_router(media_routes(worker, authorize))
    app.include_router(video_routes(worker, authorize))
    app.include_router(research_routes(worker, authorize))
    app.include_router(history_routes(worker, authorize))
    app.include_router(system_routes(worker, authorize))

    @app.get("/", response_class=HTMLResponse)
    def page(request: Request) -> Response:
        return static_response(request, page_path, "text/html; charset=utf-8",
                               {"Content-Security-Policy": PAGE_POLICY, "Cache-Control": "no-cache",
                                "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}, assets.get(page_path))

    @app.get("/static/{name:path}", include_in_schema=False)
    def static_file(name: str, request: Request):
        """Отдать файл статики панели по белому списку имён, без выхода из каталога."""
        match = STATIC_NAME.fullmatch(name)
        target = STATIC_DIR / name
        if not match or (target not in assets if assets else target.is_symlink() or not target.is_file()):
            raise HTTPException(404, "Файл не найден")
        return static_response(request, target, STATIC_TYPES[match.group(1)],
                               {"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"}, assets.get(target))
    register_task_routes(app, worker, authorize, projects, administration, router)
    return app
