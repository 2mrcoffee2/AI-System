"""Проверка текста перед отправкой в облако.

Это страховка, а не гарантия: регулярные выражения не поймут смысл. Главная защита, это режим
проекта `confidential` (облако закрыто полностью) и ваше подтверждение каждого запроса.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("токен Telegram", re.compile(r"\b[0-9]{6,12}:[A-Za-z0-9_-]{30,}\b")),
    ("приватный ключ", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("ключ Google API", re.compile(r"AIza[0-9A-Za-z_\-]{35}")),
    ("ключ sk-…", re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}")),
    ("токен GitHub", re.compile(r"\b(?:ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})")),
    ("ключ AWS", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("секрет в присваивании", re.compile(
        r"(?i)\b(?:api[_-]?key|secret|token|passw(?:or)?d|pwd)\b\s*[:=]\s*['\"]?[^\s'\"]{6,}")),
    ("e-mail", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    ("IP-адрес", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")),
    ("путь с именем пользователя", re.compile(
        r"(?i)(?:[a-z]:\\users\\[^\\\s]+|/home/[^/\s]+|/users/[^/\s]+)")),
]


@dataclass(frozen=True)
class Finding:
    kind: str
    snippet: str  # замаскированный фрагмент, чтобы сам отчёт не светил секрет


def _mask(s: str) -> str:
    s = s.strip()
    return s[:3] + "…" if len(s) > 3 else "…"


def scan(text: str, sensitive_terms: list[str] | None = None) -> list[Finding]:
    findings: list[Finding] = []
    for kind, pat in _PATTERNS:
        for m in pat.finditer(text):
            findings.append(Finding(kind, _mask(m.group(0))))
    low = text.lower()
    for term in sensitive_terms or []:
        if term and term.lower() in low:
            findings.append(Finding("запретное слово из config.yaml", _mask(term)))
    return findings
