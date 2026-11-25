"""Подставной Telegram Bot API для тестов (T19.13): getUpdates, sendMessage, sendPhoto.

Проверяет токен в пути, отдаёт очередь обновлений с учётом offset, записывает каждую
попытку отправки. Сеть не используется: это httpx.MockTransport.
"""

from __future__ import annotations

import json
import re

import httpx

PATH = re.compile(r"^/bot(?P<token>[^/]+)/(?P<method>getUpdates|sendMessage|sendPhoto)$")


class MockBotAPI:
    def __init__(self, token: str):
        self.token = token
        self.updates: list[dict] = []
        self.sent: list[dict] = []
        self.calls: list[str] = []
        self.fail: str | None = None  # "http500" | "connect" — сбой для проверки сокрытия токена

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle), trust_env=False, follow_redirects=False)

    def handle(self, request: httpx.Request) -> httpx.Response:
        match = PATH.match(request.url.path)
        if request.url.host != "api.telegram.org" or match is None:
            return httpx.Response(404, json={"ok": False, "description": "Not Found"})
        method = match["method"]
        self.calls.append(method)
        if self.fail == "connect":
            raise httpx.ConnectError("сбой соединения", request=request)
        if self.fail == "http500":
            return httpx.Response(500, json={"ok": False, "description": "Internal Server Error"})
        if match["token"] != self.token:
            return httpx.Response(401, json={"ok": False, "description": "Unauthorized"})
        if method == "getUpdates":
            offset = json.loads(request.content or b"{}").get("offset", 0)
            return httpx.Response(200, json={"ok": True, "result": [
                item for item in self.updates if item["update_id"] >= offset][:10]})
        if method == "sendMessage":
            body = json.loads(request.content)
            self.sent.append({"method": method, "chat_id": body["chat_id"], "text": body["text"]})
        else:
            self.sent.append({"method": method, "bytes": len(request.content)})
        return httpx.Response(200, json={"ok": True, "result": {"message_id": len(self.sent)}})
