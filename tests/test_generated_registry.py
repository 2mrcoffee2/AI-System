from agentos.agent.forge.forge import tool_digest
from agentos.agent.forge.generated_registry import GeneratedRegistry


def test_registry_returns_at_most_eight_relevant_schemas(tmp_path):
    class Fake:
        def embed(self, texts):
            return [[1.0, 0.0] if "target" in text else [0.0, 1.0] for text in texts]

    root = tmp_path / "generated"
    root.mkdir()
    registry = GeneratedRegistry(root, tmp_path / "index.sqlite", Fake())
    for i in range(50):
        name = f"tool_{i:02d}"
        directory = root / name
        (directory / "tests").mkdir(parents=True)
        (directory / "main.py").write_text("print('{}')")
        description = "target parser" if i == 17 else f"generic utility {i}"
        (directory / "manifest.yaml").write_text(
            f"name: {name}\nversion: 0.1.0\ndescription: {description}\n"
            "input_schema: {type: object}\noutput_schema: {type: object}\n"
            f"verified_sha256: {tool_digest(directory)}\nverified_version: 0.1.0\n")
    registry.load_all()
    found = registry.search("target", top_k=20)
    specs = registry.ollama_specs(found)
    assert len(specs) <= 8
    assert specs[0]["function"]["name"] == "tool_17"
