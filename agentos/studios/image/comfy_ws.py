"""Минимальный клиент WebSocket ComfyUI для прогресса по шагам (T17.4).

Только чтение событий с локального ComfyUI (127.0.0.1): рукопожатие RFC 6455,
текстовые кадры JSON, ответ на ping и закрытие. Бинарные кадры (превью)
пропускаются. Отдельная зависимость ради этого не нужна.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
import threading
from urllib.parse import quote, urlsplit

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_FRAME = 1_000_000


class WebSocketError(ConnectionError):
    """Сервер нарушил протокол или закрыл соединение."""


def _read_exact(sock: socket.socket, size: int, stop: threading.Event) -> bytes:
    data = bytearray()
    while len(data) < size:
        if stop.is_set():
            raise WebSocketError("остановлено")
        try:
            chunk = sock.recv(size - len(data))
        except TimeoutError:
            continue
        if not chunk:
            raise WebSocketError("соединение закрыто")
        data.extend(chunk)
    return bytes(data)


def _send(sock: socket.socket, opcode: int, payload: bytes = b"") -> None:
    """Кадр клиента всегда маскируется (RFC 6455, 5.3)."""
    mask = os.urandom(4)
    header = bytes([0x80 | opcode])
    length = len(payload)
    if length < 126:
        header += bytes([0x80 | length])
    elif length < 65536:
        header += bytes([0x80 | 126]) + struct.pack("!H", length)
    else:
        header += bytes([0x80 | 127]) + struct.pack("!Q", length)
    sock.sendall(header + mask + bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload)))


def handshake(sock: socket.socket, host: str, path: str, stop: threading.Event) -> None:
    key = base64.b64encode(os.urandom(16)).decode()
    sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                  f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
    response = bytearray()
    while b"\r\n\r\n" not in response:
        response.extend(_read_exact(sock, 1, stop))
        if len(response) > 16_384:
            raise WebSocketError("слишком длинный ответ рукопожатия")
    head = response.decode("latin-1").split("\r\n")
    if " 101 " not in head[0] + " ":
        raise WebSocketError("сервер не перешёл на WebSocket: " + head[0][:80])
    expected = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
    headers = {line.split(":", 1)[0].strip().lower(): line.split(":", 1)[1].strip() for line in head[1:] if ":" in line}
    if headers.get("sec-websocket-accept") != expected:
        raise WebSocketError("неверный Sec-WebSocket-Accept")


def read_message(sock: socket.socket, stop: threading.Event) -> tuple[int, bytes]:
    """Прочитать одно сообщение (со склейкой фрагментов)."""
    payload, message_opcode = bytearray(), None
    while True:
        first, second = _read_exact(sock, 2, stop)
        fin, opcode = first & 0x80, first & 0x0F
        if second & 0x80:
            raise WebSocketError("кадр сервера не должен быть маскирован")
        length = second & 0x7F
        if length == 126:
            length = struct.unpack("!H", _read_exact(sock, 2, stop))[0]
        elif length == 127:
            length = struct.unpack("!Q", _read_exact(sock, 8, stop))[0]
        if length > MAX_FRAME:
            raise WebSocketError("кадр больше лимита")
        data = _read_exact(sock, length, stop)
        if opcode == 0x9:
            _send(sock, 0xA, data)
            continue
        if opcode == 0xA:
            continue
        if opcode == 0x8:
            return 0x8, data
        if opcode != 0x0:
            message_opcode = opcode
        payload.extend(data)
        if len(payload) > MAX_FRAME:
            raise WebSocketError("сообщение больше лимита")
        if fin:
            return message_opcode or 0x1, bytes(payload)


class ProgressListener:
    """Фоновый поток: события ComfyUI для client_id передаются в on_event(dict)."""

    def __init__(self, endpoint: str, client_id: str, on_event, *, timeout_s: float = 1.0):
        parts = urlsplit(endpoint)
        if parts.scheme != "http" or parts.hostname != "127.0.0.1":
            raise ValueError("Прогресс читается только с локального ComfyUI http://127.0.0.1")
        self.host, self.port = parts.hostname, parts.port or 80
        self.path = "/ws?clientId=" + quote(client_id, safe="")
        self.on_event, self.timeout_s = on_event, timeout_s
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True, name="agentos-comfy-ws")
        self.error: str | None = None

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join(timeout=3)

    def _run(self):
        try:
            with socket.create_connection((self.host, self.port), timeout=3) as sock:
                sock.settimeout(self.timeout_s)
                handshake(sock, f"{self.host}:{self.port}", self.path, self.stop)
                while not self.stop.is_set():
                    opcode, data = read_message(sock, self.stop)
                    if opcode == 0x8:
                        return
                    if opcode == 0x1:
                        try:
                            event = json.loads(data)
                        except ValueError:
                            continue
                        if isinstance(event, dict):
                            self.on_event(event)
        except (OSError, WebSocketError) as error:
            # Прогресс необязателен: генерация продолжается по /history.
            if not self.stop.is_set():
                self.error = type(error).__name__
