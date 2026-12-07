from agentos.core.context import ContextBuilder
from agentos.core.router import estimate_tokens


def test_context_budget_and_priorities():
    text = ContextBuilder(80).build(spec="важная цель", step="первый шаг",
                                    repo_map="карта" * 1000, fragments="низкий приоритет",
                                    recipes="ещё ниже")
    assert estimate_tokens(text) <= 80
    assert "важная цель" in text and "первый шаг" in text
    assert "низкий приоритет" not in text


def test_context_huge_spec_is_truncated():
    text = ContextBuilder(10).build(spec="x" * 1000)
    assert estimate_tokens(text) <= 10
