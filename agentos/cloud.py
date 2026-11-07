"""Облачная эскалация (Gemini и другие OpenAI-совместимые API).

Запрос уходит только если ВСЕ условия выполнены:
  1. cloud.enabled: true в config.yaml;
  2. у проекта режим `open`;
  3. задан ключ API в переменной окружения / .env;
  4. в тексте нет секретов, e-mail, IP, путей с именем пользователя и запретных слов;
  5. вы подтвердили ТОЧНЫЙ текст запроса.
Каждая попытка (в том числе заблокированная) пишется в журнал аудита.
В облако уходит один самодостаточный запрос: никаких файлов проекта и истории диалога.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from .config import Config, CloudProviderCfg
from .privacy import scan
from .project import Project
from .router import AgentOSError


class CloudBlocked(AgentOSError):
    """Запрос в облако заблокирован политикой (не ошибка сети)."""


@dataclass(frozen=True)
class CloudProvider:
    """Один OpenAI-совместимый провайдер без сохранённого ключа."""

    name: str
    base_url: str
    model: str
    api_key_env: str

    @classmethod
    def from_config(cls, item: CloudProviderCfg) -> "CloudProvider":
        return cls(item.name, item.base_url, item.model, item.api_key_env)


@dataclass
class CloudPool:
    """Переключает провайдеров при временной ошибке и запоминает квоты."""

    providers: list[CloudProvider]
    quotas: dict[str, dict[str, str]] = field(default_factory=dict)

    @classmethod
    def from_config(cls, cfg: Config) -> "CloudPool":
        configured = cfg.cloud.providers
        if configured:
            return cls([CloudProvider.from_config(item) for item in configured])
        legacy = cfg.cloud
        return cls([CloudProvider("gemini", legacy.base_url, legacy.model, legacy.api_key_env)])

    def record_quota(self, provider: CloudProvider, headers: httpx.Headers) -> None:
        allowed = ("retry-after", "x-ratelimit-limit-requests", "x-ratelimit-limit-tokens",
                   "x-ratelimit-remaining-requests", "x-ratelimit-remaining-tokens",
                   "x-ratelimit-reset-requests", "x-ratelimit-reset-tokens")
        self.quotas[provider.name] = {
            key: value[:64] for key in allowed
            if (value := headers.get(key, "")) and all(c.isdigit() or c in ".ms " for c in value[:64])
        }


def _audit(cfg: Config, event: str, project: Project, prompt: str, **extra) -> None:
    path = Path(cfg.audit_log)
    if not path.is_absolute():
        path = cfg.root / path
    if project.id:
        path = path.parent / "projects" / project.id / path.name
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "event": event,
        "project": project.name,
        "mode": project.mode,
        "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        "prompt_chars": len(prompt),
        **extra,
    }
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def ask_cloud(
    cfg: Config,
    project: Project,
    prompt: str,
    *,
    confirm: Callable[[str], bool],
    system: str | None = None,
    client: httpx.Client | None = None,
    pool: CloudPool | None = None,
) -> str:
    cc = cfg.cloud

    def block(reason: str) -> CloudBlocked:
        _audit(cfg, "blocked", project, prompt, reason=reason)
        return CloudBlocked(reason)

    if not cc.enabled:
        raise block("облако выключено (cloud.enabled: false в config.yaml)")
    if not project.is_open:
        raise block(
            f"проект '{project.name}' в режиме '{project.mode}': облако закрыто. "
            f"Режим open включается в файле {project.path / '.agentos-project.yaml'}"
        )
    selected_pool = pool or CloudPool.from_config(cfg)
    available = [provider for provider in selected_pool.providers
                 if os.environ.get(provider.api_key_env, "")]
    if not available:
        names = ", ".join(provider.api_key_env for provider in selected_pool.providers)
        raise block(f"не задан ключ в переменной {names} (.env)")

    full_text = (system + "\n" + prompt) if system else prompt
    findings = scan(full_text, cfg.projects.sensitive_terms)
    if findings:
        kinds = sorted({f.kind for f in findings})
        raise block("в тексте найдено запрещённое для облака: " + ", ".join(kinds))

    if not confirm(full_text):
        _audit(cfg, "declined", project, full_text)
        raise CloudBlocked("вы отклонили отправку")

    messages = ([{"role": "system", "content": system}] if system else []) + [
        {"role": "user", "content": prompt}
    ]
    http = client or httpx.Client()
    last_status: int | None = None
    try:
        for provider in available:
            _audit(cfg, "sent", project, full_text, provider=provider.name, model=provider.model)
            try:
                response = http.post(
                    provider.base_url.rstrip("/") + "/chat/completions",
                    json={"model": provider.model, "messages": messages},
                    headers={"Authorization": f"Bearer {os.environ[provider.api_key_env]}"},
                    timeout=cc.timeout_s,
                )
            except httpx.HTTPError as error:
                _audit(cfg, "error", project, full_text, provider=provider.name,
                       error=type(error).__name__)
                continue
            selected_pool.record_quota(provider, response.headers)
            if response.status_code == 429 or 500 <= response.status_code < 600:
                last_status = response.status_code
                _audit(cfg, "error", project, full_text, provider=provider.name,
                       status=response.status_code, quota=selected_pool.quotas[provider.name])
                continue
            if response.status_code >= 400:
                _audit(cfg, "error", project, full_text, provider=provider.name,
                       status=response.status_code)
                raise AgentOSError(f"Облако {provider.name} вернуло HTTP {response.status_code}")
            try:
                answer = response.json()["choices"][0]["message"]["content"]
                if not isinstance(answer, str):
                    raise ValueError("нет текстового ответа")
            except (KeyError, IndexError, ValueError, TypeError) as error:
                _audit(cfg, "error", project, full_text, provider=provider.name, error="invalid_response")
                raise AgentOSError(f"Неожиданный ответ облака {provider.name}") from error
            _audit(cfg, "ok", project, full_text, provider=provider.name,
                   answer_chars=len(answer), quota=selected_pool.quotas[provider.name])
            return answer
        suffix = f" (последний HTTP {last_status})" if last_status else ""
        raise AgentOSError("Все доступные облачные провайдеры временно недоступны" + suffix)
    finally:
        if client is None:
            http.close()
