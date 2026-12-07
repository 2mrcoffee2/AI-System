"""Сборка короткого контекста для модели с явными приоритетами."""

from __future__ import annotations

from .router import estimate_tokens


class ContextBuilder:
    def __init__(self, max_tokens: int):
        if max_tokens < 1:
            raise ValueError("Бюджет контекста должен быть положительным")
        self.max_tokens = max_tokens

    def build(self, *, spec: str, step: str = "", repo_map: str = "",
              fragments: str = "", recipes: str = "") -> str:
        """Добавить части по убыванию приоритета и обрезать последнюю вместившуюся."""
        parts = [
            ("Спецификация", spec),
            ("Текущий шаг", step),
            ("Карта репозитория", repo_map),
            ("Найденные фрагменты", fragments),
            ("Рецепты", recipes),
        ]
        result = ""
        for title, value in parts:
            if not value:
                continue
            prefix = ("\n\n" if result else "") + title + ":\n"
            candidate = result + prefix + value
            if estimate_tokens(candidate) <= self.max_tokens:
                result = candidate
                continue
            room = self.max_tokens * 3 - len(result + prefix) - 3
            if room > 0:
                result += prefix + value[:room]
            break
        while result and estimate_tokens(result) > self.max_tokens:
            result = result[:-1]
        return result
