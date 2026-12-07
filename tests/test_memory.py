from agentos.core.memory import VectorIndex, chunk_markdown, chunk_python


def test_chunk_python_by_function_and_class():
    source = "def add(a, b):\n    return a + b\n\nclass Box:\n    value = 1\n"
    chunks = chunk_python(source)
    assert [(start, end) for start, end, _ in chunks] == [(1, 2), (4, 5)]
    assert "return a + b" in chunks[0][2]
    assert chunk_python("def (") == []


def test_chunk_markdown_by_heading():
    chunks = chunk_markdown("# Первое\nтекст\n## Второе\nещё\n")
    assert [start for start, _, _ in chunks] == [1, 3]
    assert chunks[1][2] == "## Второе\nещё"


def test_vector_index_returns_expected_fragment(tmp_path):
    class Fake:
        def embed(self, texts):
            return [[1.0, 0.0] if "слож" in text else [0.0, 1.0] for text in texts]

    index = VectorIndex(tmp_path / "state.sqlite", Fake())
    index.add("add.py", [(1, 2, "функция сложения")])
    index.add("read.py", [(1, 2, "чтение файла")])
    result = index.search("сложение", limit=1)
    assert result[0]["path"] == "add.py"
    assert result[0]["start_line"] == 1


def test_unchanged_chunk_is_not_reembedded(tmp_path):
    class Fake:
        def __init__(self):
            self.calls = []

        def embed(self, texts):
            self.calls.extend(texts)
            return [[float(len(text)), 1.0] for text in texts]

    model = Fake()
    index = VectorIndex(tmp_path / "state.sqlite", model)
    index.add("module.py", [(1, 2, "def a():\n    return 1"),
                            (4, 5, "def b():\n    return 2")])
    index.add("module.py", [(1, 2, "def a():\n    return 1"),
                            (4, 5, "def b():\n    return 3")])
    assert model.calls == ["def a():\n    return 1", "def b():\n    return 2",
                           "def b():\n    return 3"]
