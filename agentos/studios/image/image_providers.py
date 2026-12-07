"""Контракт доверенных адаптеров 2D. Поставляемый реестр пуст."""

import os
from typing import Protocol


class ImageProvider(Protocol):
    name: str
    destination: str
    external: bool
    key_env: str | None
    accepts_reference: bool

    def available(self) -> bool:
        """Проверить настройку. Локальный адаптер может проверить свой loopback API."""
        ...

    def generate(self, prompt: str, reference: bytes | None,
                 key: str | None) -> tuple[bytes, str]:
        """Вернуть bitmap и MIME. Адаптер отвечает за тайм-аут запроса."""
        ...


def provider_ready(adapter: ImageProvider, cloud_enabled: bool) -> bool:
    if adapter.external and not (cloud_enabled and adapter.key_env and os.getenv(adapter.key_env)):
        return False
    return adapter.available()


def require_provider(adapters, identifier, *, cloud_enabled, privacy, confirmed, reference):
    adapter = adapters.get(identifier)
    if adapter is None:
        raise LookupError("Провайдер изображений не настроен")
    if adapter.external and (privacy != "open" or not confirmed):
        raise PermissionError("Нужен открытый проект и согласие на передачу данных")
    if not provider_ready(adapter, cloud_enabled):
        raise LookupError("Провайдер недоступен. Проверьте локальную настройку")
    if reference is not None and not adapter.accepts_reference:
        raise ValueError("Провайдер не принимает референсы")
    return adapter
