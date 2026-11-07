"""Очистка старых контейнеров Agent-OS после ночного прогона."""

from __future__ import annotations

from datetime import datetime, timezone
import subprocess


def old_container_ids(rows: list[tuple[str, str, str]], now: datetime,
                      max_age_seconds: int = 3600) -> list[str]:
    """Отобрать только контейнеры agentos-* старше заданного срока."""
    found = []
    for identifier, name, started in rows:
        if not name.startswith("agentos-"):
            continue
        try:
            timestamp = datetime.fromisoformat(started.replace("Z", "+00:00"))
        except ValueError:
            continue
        if (now - timestamp).total_seconds() > max_age_seconds:
            found.append(identifier)
    return found


def cleanup(dry_run: bool = True) -> list[str]:
    """Прочитать Docker и удалить только отобранные контейнеры."""
    listing = subprocess.run(["docker", "ps", "-a", "--filter", "name=agentos-",
                              "--format", "{{.ID}} {{.Names}}"], capture_output=True,
                             text=True, check=True)
    rows = []
    for line in listing.stdout.splitlines():
        fields = line.split(maxsplit=1)
        if len(fields) != 2:
            continue
        identifier, name = fields
        detail = subprocess.run(["docker", "inspect", "--format", "{{.Created}}", identifier],
                                capture_output=True, text=True, check=True)
        rows.append((identifier, name, detail.stdout.strip()))
    selected = old_container_ids(rows, datetime.now(timezone.utc))
    if selected and not dry_run:
        subprocess.run(["docker", "rm", "-f", *selected], check=True)
    return selected
