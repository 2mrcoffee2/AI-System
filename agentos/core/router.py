"""Роутер моделей: единая точка доступа к локальным моделям через Ollama.

Агенты просят модель по РОЛИ (fast / coder / heavy / small / embed), а не по имени.
Контекст, температура и режим размышлений берутся из config.yaml и передаются
в КАЖДОМ запросе, поэтому поведение не зависит от глобальных настроек Ollama.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from .config import Config, RoleCfg


class AgentOSError(Exception):
    """Базовая ошибка Agent-OS."""


class OllamaUnavailable(AgentOSError):
    """Ollama не отвечает по адресу из config.yaml."""


class OllamaTimeout(AgentOSError):
    """Истёк тайм-аут обращения к Ollama."""


class ModelNotInstalled(AgentOSError):
    """Модель из конфига не установлена в Ollama."""


class ContextOverflow(AgentOSError):
    """Запрос не помещается в контекстное окно роли. Ollama молча обрезал бы его."""


class StructuredOutputError(AgentOSError):
    """Модель не смогла вернуть JSON по схеме за допустимое число попыток."""

    def __init__(self, message, *, detail=""):
        super().__init__(message)
        self.detail = detail


def estimate_tokens(text: str) -> int:
    """Грубая оценка числа токенов (кириллица и код ~3 символа на токен)."""
    return len(text) // 3 + 1


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict[str, Any]


@dataclass
class ChatResult:
    role: str
    model: str
    content: str
    thinking: str = ""
    done_reason: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_s: float = 0.0
    load_s: float = 0.0
    prompt_eval_s: float = 0.0
    eval_s: float = 0.0
    parsed: Any = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def tokens_per_s(self) -> float:
        return self.completion_tokens / self.eval_s if self.eval_s > 0 else 0.0

    @property
    def prompt_tokens_per_s(self) -> float:
        return self.prompt_tokens / self.prompt_eval_s if self.prompt_eval_s > 0 else 0.0


def _ns(value: Any) -> float:
    return float(value or 0) / 1e9


def parse_tool_calls(message: dict, tools: list[dict] | None) -> list[ToolCall]:
    """Разобрать вызовы Ollama или текстовый резервный формат известных инструментов."""
    known = {item.get("function", {}).get("name") for item in tools or []}
    calls: list[ToolCall] = []
    raw_calls = message.get("tool_calls") or []
    if not raw_calls:
        content = message.get("content", "") or ""
        candidates = re.findall(r"<tool_call>\s*(.*?)\s*</tool_call>", content, re.DOTALL)
        if not candidates:
            candidates = re.findall(r"```(?:json)?\s*(.*?)\s*```", content, re.DOTALL)
        for candidate in candidates:
            try:
                raw_calls.append(json.loads(candidate))
            except json.JSONDecodeError:
                continue
    for raw in raw_calls:
        function = raw.get("function", raw) if isinstance(raw, dict) else {}
        name = function.get("name")
        if name not in known:
            continue
        arguments = function.get("arguments", {})
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError:
                continue
        if isinstance(arguments, dict):
            calls.append(ToolCall(name, arguments))
    return calls


class Router:
    def __init__(self, cfg: Config, client: httpx.Client | None = None):
        self.cfg = cfg
        self._base = cfg.ollama.base_url.rstrip("/")
        self._client = client or httpx.Client()

    # ---------- служебное ----------
    def role(self, name: str) -> RoleCfg:
        try:
            return self.cfg.roles[name]
        except KeyError:
            raise AgentOSError(
                f"Неизвестная роль '{name}'. Доступны: {', '.join(self.cfg.roles)}"
            ) from None

    def _request(self, method: str, path: str, *, body: dict | None = None,
                 timeout: float = 30) -> dict:
        url = self._base + path
        try:
            r = self._client.request(method, url, json=body, timeout=timeout)
        except httpx.ConnectError as e:
            raise OllamaUnavailable(
                f"Ollama не отвечает на {self._base}. Запущена ли она в Windows? "
                f"Из WSL нужен режим networkingMode=mirrored. ({e})"
            ) from e
        except httpx.TimeoutException as e:
            raise OllamaTimeout(f"Тайм-аут {timeout:.0f} с на {path}") from e
        if r.status_code == 404:
            raise ModelNotInstalled(f"Ollama ответила 404 на {path}: {r.text[:300]}")
        if r.status_code >= 400:
            raise AgentOSError(f"Ollama вернула {r.status_code} на {path}: {r.text[:500]}")
        return r.json()

    def ping(self) -> str:
        return self._request("GET", "/api/version").get("version", "?")

    def installed_models(self, *, timeout=30) -> set[str]:
        data = self._request("GET", "/api/tags", timeout=timeout)
        return {m["name"] for m in data.get("models", [])}

    def running(self) -> list[dict]:
        return self._request("GET", "/api/ps").get("models", [])

    def unload(self, model: str) -> None:
        """Выгрузить модель перед сменой тяжёлой роли."""
        self._request("POST", "/api/generate", body={"model": model, "prompt": "",
                                                "keep_alive": 0, "stream": False})

    def check_roles(self) -> list[tuple[str, str, bool]]:
        installed = self.installed_models()
        out = []
        for name, rc in self.cfg.roles.items():
            m = rc.model
            ok = m in installed or (":" not in m and f"{m}:latest" in installed)
            out.append((name, m, ok))
        return out

    # ---------- чат ----------
    def chat(
        self,
        role: str,
        messages: list[dict],
        *,
        schema: type[BaseModel] | None = None,
        think: bool | None = None,
        num_predict: int | None = None,
        num_ctx: int | None = None,
        tools: list[dict] | None = None,
        max_retries: int = 2,
        keep_alive: int | str | None = None,
        temperature: float | None = None,
        timeout_s: float | None = None,
        recover_json=None,
    ) -> ChatResult:
        """Один вызов модели роли. Со `schema` вернёт результат с заполненным `.parsed`."""
        rc = self.role(role)
        overrides = {k: v for k, v in (("temperature", temperature), ("timeout_s", timeout_s)) if v is not None}
        if overrides:
            rc = rc.model_copy(update=overrides)
        msgs = list(messages)
        last_error = ""
        for _ in range(max_retries + 1):
            res = self._chat_once(role, rc, msgs, schema, think, num_predict, num_ctx, tools, keep_alive)
            if schema is None:
                return res
            try:
                if res.done_reason == "length":
                    last_error = "достигнут лимит вывода"
                    continue
                res.parsed = (schema.model_validate(recover_json(res.content)) if recover_json
                              else schema.model_validate_json(res.content))
                return res
            except ValidationError as e:
                issues = e.errors(include_input=False)
                codes = {entry["type"] for entry in issues}
                last_error = ("пустой ответ" if not res.content.strip() else
                              "невалидный JSON" if "json_invalid" in codes else "JSON не соответствует схеме")
                if res.content.strip() and "json_invalid" not in codes:
                    fields = schema.model_fields
                    last_error += " (" + ", ".join(
                        f"{entry['loc'][0] if entry['loc'] and entry['loc'][0] in fields else 'JSON'}: {entry['type']}"
                        for entry in issues[:6]) + ")"
                msgs = msgs + [
                    {"role": "assistant", "content": res.content},
                    {"role": "user", "content": (
                        f"Ответ не соответствует схеме JSON ({last_error}). "
                        "Верни ТОЛЬКО корректный JSON строго по схеме, без пояснений."
                    )},
                ]
        raise StructuredOutputError(
            f"Роль '{role}' ({rc.model}) не вернула валидный JSON за {max_retries + 1} попыток: {last_error}",
            detail=last_error,
        )

    def _chat_once(self, role, rc, msgs, schema, think, num_predict, num_ctx, tools, keep_alive) -> ChatResult:
        ctx = num_ctx or rc.num_ctx
        est = sum(estimate_tokens(str(m.get("content", ""))) for m in msgs)
        if tools:
            est += estimate_tokens(json.dumps(tools, ensure_ascii=False))
        if est > ctx * 0.95:
            raise ContextOverflow(
                f"Запрос ≈{est} токенов, окно роли '{role}' = {ctx}. "
                "Сократите вход (карта репозитория, диффы) или увеличьте num_ctx в config.yaml."
            )

        options: dict[str, Any] = {"num_ctx": ctx, "temperature": rc.temperature}
        if num_predict:
            options["num_predict"] = num_predict
        body: dict[str, Any] = {
            "model": rc.model,
            "messages": msgs,
            "stream": False,
            "options": options,
            "keep_alive": keep_alive if keep_alive is not None else rc.keep_alive or self.cfg.ollama.keep_alive,
        }
        if tools:
            body["tools"] = tools
        eff_think = think if think is not None else rc.think
        if eff_think is not None:
            body["think"] = eff_think
        if schema is not None:
            body["format"] = schema.model_json_schema()

        data = self._request("POST", "/api/chat", body=body, timeout=rc.timeout_s)
        msg = data.get("message", {})
        res = ChatResult(
            role=role,
            model=rc.model,
            content=msg.get("content") or "",
            thinking=msg.get("thinking", "") or "",
            done_reason=data.get("done_reason", ""),
            prompt_tokens=int(data.get("prompt_eval_count", 0) or 0),
            completion_tokens=int(data.get("eval_count", 0) or 0),
            total_s=_ns(data.get("total_duration")),
            load_s=_ns(data.get("load_duration")),
            prompt_eval_s=_ns(data.get("prompt_eval_duration")),
            eval_s=_ns(data.get("eval_duration")),
            tool_calls=parse_tool_calls(msg, tools),
            raw=data,
        )
        # Ollama молча обрезает вход, если он не влез в окно: ловим это явно.
        if res.prompt_tokens >= ctx - 8:
            raise ContextOverflow(
                f"Вход роли '{role}' занял {res.prompt_tokens} из {ctx} токенов и мог быть обрезан."
            )
        if res.done_reason == "length" and schema is None and not num_predict:
            raise ContextOverflow(
                f"Генерация роли '{role}' упёрлась в окно {ctx} токенов: ответ неполный."
            )
        return res

    # ---------- эмбеддинги ----------
    def embed(self, texts: list[str], role: str = "embed") -> list[list[float]]:
        rc = self.role(role)
        body = {"model": rc.model, "input": texts, "keep_alive": rc.keep_alive or self.cfg.ollama.keep_alive}
        data = self._request("POST", "/api/embed", body=body, timeout=rc.timeout_s)
        return data.get("embeddings", [])
