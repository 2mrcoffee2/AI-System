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
from pathlib import Path

import httpx

from .config import Config
from .privacy import scan
from .project import Project
from .router import AgentOSError


class CloudBlocked(AgentOSError):
    """Запрос в облако заблокирован политикой (не ошибка сети)."""


def _audit(cfg: Config, event: str, project: Project, prompt: str, **extra) -> None:
    path = Path(cfg.audit_log)
    if not path.is_absolute():
        path = cfg.root / path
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
    api_key = os.environ.get(cc.api_key_env, "")
    if not api_key:
        raise block(f"не задан ключ в переменной {cc.api_key_env} (.env)")

    full_text = (system + "\n" + prompt) if system else prompt
    findings = scan(full_text, cfg.projects.sensitive_terms)
    if findings:
        kinds = sorted({f.kind for f in findings})
        raise block("в тексте найдено запрещённое для облака: " + ", ".join(kinds))

    if not confirm(full_text):
        _audit(cfg, "declined", project, prompt)
        raise CloudBlocked("вы отклонили отправку")

    _audit(cfg, "sent", project, prompt, model=cc.model)
    messages = ([{"role": "system", "content": system}] if system else []) + [
        {"role": "user", "content": prompt}
    ]
    http = client or httpx.Client()
    try:
        r = http.post(
            cc.base_url.rstrip("/") + "/chat/completions",
            json={"model": cc.model, "messages": messages},
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=cc.timeout_s,
        )
    except httpx.HTTPError as e:
        _audit(cfg, "error", project, prompt, error=type(e).__name__)
        raise AgentOSError(f"Сеть: {type(e).__name__}: {e}") from e
    if r.status_code >= 400:
        _audit(cfg, "error", project, prompt, status=r.status_code)
        raise AgentOSError(f"Облако вернуло {r.status_code}: {r.text[:300]}")
    try:
        answer = r.json()["choices"][0]["message"]["content"]
    except (KeyError, IndexError, ValueError) as e:
        raise AgentOSError(f"Неожиданный ответ облака: {r.text[:300]}") from e
    _audit(cfg, "ok", project, prompt, answer_chars=len(answer))
    return answer
