"""Генерация черновиков сообщений через локальную модель."""

from __future__ import annotations

from string import Template

from .communications import CommStore


def generate_draft(store: CommStore, router, contact_id: str, template_name: str,
                   topic: str, tone: str = "нейтральный", role: str = "small") -> str:
    """Сохранить только черновик; отправка здесь отсутствует."""
    contact = store.contact(contact_id)
    if contact["unsubscribed_at"]:
        raise ValueError("Получатель отписался")
    if not topic.strip() or len(topic) > 1000 or not tone.strip() or len(tone) > 100:
        raise ValueError("Укажите тему и краткий тон сообщения")
    try:
        template = Template(store.template(template_name)).substitute(
            name=contact["name"], topic=topic, tone=tone)
    except (KeyError, ValueError) as error:
        raise ValueError(f"В шаблоне неизвестное поле персонализации: {error}") from error
    prompt = ("Составь один черновик сообщения по шаблону. Не отправляй его. "
              f"Тон: {tone}. Имя получателя: {contact['name']}. Тема: {topic}.\n"
              f"Шаблон:\n{template}")
    answer = router.chat(role, [{"role": "user", "content": prompt}], num_predict=600).content
    if not answer.strip():
        raise ValueError("Модель вернула пустой черновик")
    return store.draft(contact_id, answer.strip())
