from agentos.agent.recipes import RecipeManager
from agentos.core.router import estimate_tokens
from agentos.core.state import Store


def test_five_recipe_queries_and_budget(tmp_path):
    words = ["cli", "fastapi", "pytest", "парсер", "telegram"]

    class Fake:
        def embed(self, texts):
            result = []
            for text in texts:
                lower = text.casefold()
                selected = next((i for i, word in enumerate(words) if word in lower), 0)
                result.append([1.0 if i == selected else 0.0 for i in range(len(words))])
            return result

    manager = RecipeManager(tmp_path / "skills", Store(tmp_path / "state.sqlite"), Fake())
    for name, word in zip(["python-cli", "fastapi-service", "pytest-project", "file-parser", "telegram-bot"], words):
        manager.add(name, f"# {word}\nШаги для {word}")
    assert len(manager.list()) == 5
    for word in words:
        selected = manager.select(word, max_tokens=80, limit=1)
        assert word in selected.casefold()
        assert estimate_tokens(selected) <= 80
