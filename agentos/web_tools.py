"""Ограниченные веб-поиск и загрузка на хосте с проверкой каждого адреса."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
from html.parser import HTMLParser
import http.client
import ipaddress
import socket
import ssl
import time
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlsplit
import xml.etree.ElementTree as ET
import json

from pydantic import BaseModel, Field

from .privacy import scan
from .project import Project
from .config import Config
from .tools.base import ToolError
from .tools.base import Tool, ToolRegistry


class WebBlocked(ToolError):
    """Адрес или запрос отклонён политикой веб-доступа."""


@dataclass(frozen=True)
class WebPage:
    url: str
    markdown: str
    fetched_at: str


@dataclass(frozen=True)
class SearchHit:
    title: str
    url: str
    description: str


class WebSearchArgs(BaseModel):
    query: str = Field(min_length=1, max_length=1000, description="Поисковый запрос")
    limit: int = Field(default=5, ge=1, le=20)


class WebFetchArgs(BaseModel):
    url: str = Field(min_length=1, max_length=2048, description="Адрес публичной страницы")


class _Markdown(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.suppressed = 0
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript"}:
            self.suppressed += 1
        elif not self.suppressed and tag == "a":
            self.parts.append("[")
            self.links.append(dict(attrs).get("href", ""))
        elif not self.suppressed and tag in {"h1", "h2", "h3"}:
            self.parts.append("\n" + "#" * int(tag[1]) + " ")
        elif not self.suppressed and tag in {"p", "div", "br", "li", "h1", "h2", "h3"}:
            self.parts.append("\n" + ("- " if tag == "li" else ""))

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript"} and self.suppressed:
            self.suppressed -= 1
        elif not self.suppressed and tag == "a" and self.links:
            self.parts.append("](" + self.links.pop() + ")")
        elif not self.suppressed and tag in {"p", "div", "li", "h1", "h2", "h3"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.suppressed:
            self.parts.append(data)

    def text(self) -> str:
        return "\n".join(line.strip() for line in "".join(self.parts).splitlines() if line.strip())


def _resolve_public(host: str) -> list[str]:
    try:
        addresses = {item[4][0] for item in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)}
    except OSError as error:
        raise WebBlocked("Не удалось разрешить адрес сайта") from error
    if not addresses:
        raise WebBlocked("Адрес не разрешён DNS")
    return sorted(addresses)


def _public_address(url: str, resolver) -> tuple[str, str, int]:
    try:
        parsed = urlsplit(url)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as error:
        raise WebBlocked("Некорректный адрес сайта") from error
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise WebBlocked("Разрешены только публичные HTTP(S)-адреса без учётных данных")
    host = parsed.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        raise WebBlocked("Локальные адреса запрещены")
    try:
        ips = [host] if ipaddress.ip_address(host) else []
    except ValueError:
        ips = resolver(host)
    try:
        public = bool(ips) and all(ipaddress.ip_address(ip).is_global for ip in ips)
    except ValueError as error:
        raise WebBlocked("DNS вернул некорректный IP-адрес") from error
    if not public:
        raise WebBlocked("Частные, локальные и link-local адреса запрещены")
    return host, ips[0], port


def _pinned_fetch(url: str, ip: str, max_bytes: int, timeout_s: float):
    """Подключиться к проверенному IP, сохранив исходное имя для TLS и Host."""
    parsed = urlsplit(url)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    host = parsed.hostname
    deadline = time.monotonic() + timeout_s
    context = ssl.create_default_context()
    connection = (http.client.HTTPSConnection(host, port, timeout=timeout_s, context=context)
                  if parsed.scheme == "https" else http.client.HTTPConnection(host, port, timeout=timeout_s))
    sock = socket.create_connection((ip, port), timeout=timeout_s)
    connection.sock = (context.wrap_socket(sock, server_hostname=host)
                       if parsed.scheme == "https" else sock)
    target = parsed.path or "/"
    if parsed.query:
        target += "?" + parsed.query
    try:
        connection.sock.settimeout(max(0.001, deadline - time.monotonic()))
        connection.request("GET", target, headers={"Host": host, "User-Agent": "Agent-OS/0.1"})
        connection.sock.settimeout(max(0.001, deadline - time.monotonic()))
        response = connection.getresponse()
        chunks = []
        length = 0
        while length <= max_bytes:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise WebBlocked("Превышено время загрузки сайта")
            connection.sock.settimeout(remaining)
            chunk = response.read(min(65_536, max_bytes + 1 - length))
            if not chunk:
                break
            chunks.append(chunk)
            length += len(chunk)
        body = b"".join(chunks)
        return response.status, {key.lower(): value for key, value in response.getheaders()}, body
    finally:
        connection.close()


class WebClient:
    def __init__(self, cfg: Config, project: Project, confirm=None,
                 resolver=_resolve_public, fetcher=_pinned_fetch,
                 max_bytes: int = 2_000_000, timeout_s: float = 15):
        self.cfg = cfg
        self.project = project
        self.confirm = confirm
        self.resolver = resolver
        self.fetcher = fetcher
        self.max_bytes = max_bytes
        self.timeout_s = timeout_s

    def _audit(self, event: str, text: str, **details) -> None:
        path = Path(self.cfg.root) / "logs" / "web_audit.jsonl"
        if self.project.id:
            path = path.parent / "projects" / self.project.id / path.name
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {"timestamp": datetime.now(timezone.utc).isoformat(), "event": event,
                  "project": self.project.name,
                  "request_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                  **details}
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _authorize(self, text: str) -> None:
        decoded = text
        for _ in range(8):
            next_text = unquote(decoded)
            if next_text == decoded:
                break
            decoded = next_text
        else:
            self._audit("blocked", text, reason="encoding")
            raise WebBlocked("Слишком много уровней кодирования адреса")
        terms = list(self.cfg.projects.sensitive_terms)
        if not self.project.is_open:
            terms.append(self.project.name)
        findings = scan(decoded, terms)
        if findings:
            self._audit("blocked", text, reason="privacy")
            raise WebBlocked("В запросе обнаружены секреты или конфиденциальные данные")
        if not self.project.is_open and not (self.confirm and self.confirm(text)):
            self._audit("declined", text)
            raise WebBlocked("Веб-запрос не подтверждён человеком")
        self._audit("approved", text)

    def _fetch(self, url: str) -> tuple[str, bytes, str]:
        deadline = time.monotonic() + self.timeout_s
        for _ in range(6):
            self._authorize(url)
            try:
                _, ip, _ = _public_address(url, self.resolver)
            except WebBlocked:
                self._audit("blocked", url, reason="address")
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise WebBlocked("Превышено время загрузки сайта")
            try:
                self._audit("sent", url)
                status, headers, body = self.fetcher(url, ip, self.max_bytes, remaining)
            except WebBlocked:
                self._audit("error", url, error="WebBlocked")
                raise
            except (OSError, TimeoutError) as error:
                self._audit("error", url, error=type(error).__name__)
                raise WebBlocked(f"Ошибка загрузки сайта: {type(error).__name__}") from error
            headers = {key.lower(): value for key, value in headers.items()}
            if 300 <= status < 400 and "location" in headers:
                url = urljoin(url, headers["location"])
                continue
            if 300 <= status < 400:
                raise WebBlocked("Сайт вернул перенаправление без адреса")
            if status >= 400:
                self._audit("error", url, status=status)
                raise WebBlocked(f"Сайт вернул HTTP {status}")
            if len(body) > self.max_bytes:
                self._audit("blocked", url, reason="size")
                raise WebBlocked("Ответ сайта превышает лимит размера")
            self._audit("ok", url, status=status, bytes=len(body))
            return url, body, headers.get("content-type", "")
        raise WebBlocked("Слишком много перенаправлений")

    def fetch(self, url: str) -> WebPage:
        final_url, body, content_type = self._fetch(url)
        if content_type and not any(kind in content_type.lower() for kind in ("text/", "html", "xml", "json")):
            raise WebBlocked("Поддерживаются только текстовые страницы")
        text = body.decode("utf-8", "replace")
        if "html" in content_type or text.lstrip().lower().startswith("<!doctype html"):
            parser = _Markdown()
            parser.feed(text)
            text = parser.text()
        return WebPage(final_url, text[:self.max_bytes], datetime.now(timezone.utc).isoformat())

    def search(self, query: str, limit: int = 10) -> list[SearchHit]:
        url = "https://www.bing.com/search?format=rss&q=" + quote(query)
        _, body, _ = self._fetch(url)
        try:
            root = ET.fromstring(body)
        except ET.ParseError as error:
            raise WebBlocked("Поиск вернул некорректный XML") from error
        return [SearchHit(item.findtext("title", ""), item.findtext("link", ""),
                          item.findtext("description", ""))
                for item in root.findall("./channel/item")[:max(1, min(limit, 20))]]


def register_web_tools(registry: ToolRegistry, client: WebClient) -> None:
    """Добавить инструменты хоста; сам клиент проверяет адрес и политику проекта."""
    def search(args: WebSearchArgs) -> str:
        return json.dumps([hit.__dict__ for hit in client.search(args.query, args.limit)],
                          ensure_ascii=False)

    def fetch(args: WebFetchArgs) -> str:
        page = client.fetch(args.url)
        return f"Источник: {page.url}\nДата загрузки: {page.fetched_at}\n\n{page.markdown}"

    registry.register(Tool("web_search", "Поиск публичной документации в интернете.",
                           WebSearchArgs, search, risky=True))
    registry.register(Tool("web_fetch", "Загрузить публичную текстовую страницу.",
                           WebFetchArgs, fetch, risky=True))
