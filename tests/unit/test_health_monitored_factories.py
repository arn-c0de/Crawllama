"""The monitored LLM/RAG factories build real project classes."""
import json

from core.health import integration


def test_create_monitored_llm_client_uses_config_factory(tmp_path, monkeypatch):
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({"llm": {"provider": "ollama", "model": "m"}}), encoding="utf-8")

    class FakeClient:
        def generate(self, prompt):
            return f"answer:{prompt}"

    seen = {}

    def fake_factory(llm_config):
        seen["llm_config"] = llm_config
        return FakeClient()

    monkeypatch.setattr("core.cloud_llm_client.create_llm_client_from_config", fake_factory)

    client = integration.create_monitored_llm_client(str(config_path))

    assert seen["llm_config"] == {"provider": "ollama", "model": "m"}
    assert client.generate("hi") == "answer:hi"
    assert client.generate.__name__ == "monitored_generate"


def test_create_monitored_rag_wraps_search(tmp_path, monkeypatch):
    class FakeRAG:
        def __init__(self, persist_dir):
            self.persist_dir = persist_dir

        def search(self, query, top_k=3):
            return [query, top_k]

    monkeypatch.setattr("tools.rag.RAGManager", FakeRAG)

    rag = integration.create_monitored_rag(str(tmp_path))

    assert rag.persist_dir == str(tmp_path)
    assert rag.search("q", top_k=2) == ["q", 2]
    assert rag.search.__name__ == "monitored_search"
