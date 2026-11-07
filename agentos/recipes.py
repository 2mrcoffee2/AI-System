"""Процедурные рецепты Agent-OS с поиском по описанию."""

from __future__ import annotations

from pathlib import Path
import re

from .memory import VectorIndex
from .router import estimate_tokens
from .state import Store


class RecipeManager:
    def __init__(self, directory: str | Path, store: Store, router):
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.store = store
        self.index = VectorIndex(store.path, router)

    def add(self, name: str, text: str) -> Path:
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", name):
            raise ValueError("Имя рецепта: латинские буквы, цифры, дефис или подчёркивание")
        if not text.strip():
            raise ValueError("Пустой рецепт")
        path = self.directory / f"{name}.md"
        path.write_text(text.rstrip() + "\n", encoding="utf-8")
        self.store.save_recipe(name, text)
        self.index.add(f"recipes/{name}.md", [(1, len(text.splitlines()), text)])
        return path

    def load(self) -> None:
        for path in sorted(self.directory.glob("*.md")):
            self.add(path.stem, path.read_text(encoding="utf-8"))

    def list(self) -> list[str]:
        return [row["name"] for row in self.store.recipes()]

    def select(self, query: str, max_tokens: int = 800, limit: int = 3) -> str:
        hits = [hit for hit in self.index.search(query, limit=50)
                if hit["path"].startswith("recipes/")][:limit]
        selected = []
        for hit in hits:
            candidate = "\n\n".join([*selected, hit["content"]])
            if estimate_tokens(candidate) <= max_tokens:
                selected.append(hit["content"])
        return "\n\n".join(selected)


def propose_recipe(store: Store, task_id: str) -> tuple[str, str]:
    """Подготовить текст по успешной задаче, не активируя рецепт."""
    task = store.task(task_id)
    if task["status"] != "done":
        raise ValueError("Рецепт можно предложить только из успешного запуска")
    with store.connection() as db:
        summary = db.execute("SELECT text FROM summaries WHERE task_id=?", (task_id,)).fetchone()
    name = "recipe-" + task_id[:12]
    text = (f"# {name}\n\n## Когда применять\n\n{task['request'].strip()}\n\n"
            "## Проверенный ход работы\n\n"
            + (summary["text"] if summary else "Смотрите журнал подтверждённого запуска.")
            + f"\n\nИсточник: задача {task_id}.\n")
    return name, text
