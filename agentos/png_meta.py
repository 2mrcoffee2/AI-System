"""T19.10: параметры генерации внутри PNG (чанки iTXt) без перекодирования пикселей."""

from __future__ import annotations

import struct
import zlib

SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_TEXT = 64_000


def _chunks(data: bytes):
    position = len(SIGNATURE)
    while position + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[position:position + 8])
        end = position + 12 + length
        if end > len(data):
            raise ValueError("PNG обрезан")
        yield kind, position, end
        position = end


def itxt_chunk(keyword: str, text: str) -> bytes:
    """Чанк iTXt: UTF-8, без сжатия, без языка (подходит для кириллицы, в отличие от tEXt)."""
    key = keyword.encode("latin-1")
    if not 1 <= len(key) <= 79 or b"\0" in key:
        raise ValueError("Ключ чанка PNG — от 1 до 79 латинских символов")
    body = text.encode("utf-8")[:MAX_TEXT]
    payload = key + b"\0\0\0\0\0" + body  # флаг и метод сжатия, пустые язык и перевод ключа
    return struct.pack(">I", len(payload)) + b"iTXt" + payload + struct.pack(">I", zlib.crc32(b"iTXt" + payload))


def with_text(data: bytes, entries: dict[str, str]) -> bytes:
    """PNG с добавленными текстовыми чанками перед IEND; прежние чанки с теми же ключами убираются."""
    if not data.startswith(SIGNATURE):
        raise ValueError("Это не PNG")
    keys = {key.encode("latin-1") for key in entries}
    parts, iend = [data[:len(SIGNATURE)]], None
    for kind, start, end in _chunks(data):
        if kind == b"IEND":
            iend = data[start:end]
            break
        if kind in {b"tEXt", b"iTXt", b"zTXt"} and data[start + 8:end - 4].split(b"\0", 1)[0] in keys:
            continue
        parts.append(data[start:end])
    if iend is None:
        raise ValueError("В PNG нет IEND")
    parts += [itxt_chunk(key, value) for key, value in entries.items()]
    parts.append(iend)
    return b"".join(parts)


def a1111_text(parameters: dict) -> str:
    """Строка parameters в привычном формате AUTOMATIC1111: её читают многие просмотрщики."""
    lines = [str(parameters.get("prompt_sent") or parameters.get("prompt") or "")]
    if parameters.get("negative_prompt"):
        lines.append("Negative prompt: " + str(parameters["negative_prompt"]))
    fields = [("Steps", "steps"), ("Sampler", "sampler"), ("CFG scale", "cfg"), ("Seed", "seed"), ("Model", "checkpoint")]
    tail = [f"{title}: {parameters[key]}" for title, key in fields if parameters.get(key) is not None]
    if parameters.get("width") and parameters.get("height"):
        tail.insert(4, f"Size: {parameters['width']}x{parameters['height']}")
    if parameters.get("preset"):
        tail.append(f"Preset: {parameters['preset']}")
    lines.append(", ".join(tail))
    return "\n".join(lines)
