"""Embeddings from an installed Ollama model, e.g. a multilingual one."""
import logging
import math
from contextlib import closing

import requests

from core.llm_client import DEFAULT_KEEP_ALIVE, exit_unload_wanted, set_exit_unload
from core.model_registry import DEFAULT_OLLAMA_BASE_URL
from core.ollama_http import OllamaSession, check_status, failure_message, json_object, normalize_base_url
from tools.rag_search import EmbeddingUnavailable

logger = logging.getLogger("crawllama")

_BATCH_SIZE = 16
# Loading the model can take a while when the computer is busy
_TIMEOUT_SECONDS = 120
# Passages have at most 800 characters. The default context would reserve far more memory.
_CONTEXT_TOKENS = 1024


class OllamaEncoder:
    """Encode text with the Ollama server that also answers the questions."""

    def __init__(self, base_url: str, model: str, *, unload_on_exit: bool = False):
        self.model = model
        self.unload_on_exit = unload_on_exit
        #: stored with the index, so vectors of different models are never compared
        self.name = f"ollama:{model}"
        self._base_url = normalize_base_url(base_url)
        self._url = f"{self._base_url}/api/embed"

    def __call__(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        try:
            with OllamaSession() as session:
                for start in range(0, len(texts), _BATCH_SIZE):
                    vectors.extend(self._encode(session, texts[start:start + _BATCH_SIZE]))
            if vectors and any(len(vector) != len(vectors[0]) for vector in vectors):
                raise ValueError("Ollama embeddings have different dimensions")
        except (requests.RequestException, ValueError, OverflowError) as error:
            status = getattr(getattr(error, "response", None), "status_code", None)
            reason = "The model is not installed" if status == 404 else failure_message(error)
            logger.error("Document search with the Ollama model in rag.ollama_embedding_model failed: %s", reason)
            raise EmbeddingUnavailable(reason) from error
        return vectors

    def _encode(self, session: OllamaSession, texts: list[str]) -> list[list[float]]:
        with closing(session.post(self._url, timeout=_TIMEOUT_SECONDS, json={
            "model": self.model, "input": texts, "truncate": True, "options": {"num_ctx": _CONTEXT_TOKENS},
        })) as response:
            check_status(response)
            set_exit_unload(self._base_url, self.model, self.unload_on_exit)
            vectors = json_object(response).get("embeddings")
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise ValueError("Expected one Ollama embedding per text")
        for vector in vectors:
            if not isinstance(vector, list) or not vector or not all(
                type(x) in (float, int) and math.isfinite(x) for x in vector
            ):
                raise ValueError("Invalid Ollama embedding")
        return vectors


def configured_encoder(config: dict) -> OllamaEncoder | None:
    """The Ollama model named in the config, or None for the built-in one."""
    model = config.get("rag", {}).get("ollama_embedding_model")
    if not isinstance(model, str) or not model.strip():
        return None
    llm = config.get("llm", {})
    # With a cloud provider, base_url is not an Ollama server
    local = llm.get("provider", "ollama") == "ollama"
    base_url = (llm.get("base_url") if local else None) or DEFAULT_OLLAMA_BASE_URL
    unload = exit_unload_wanted(llm.get("unload_on_exit", False), llm.get("keep_alive", DEFAULT_KEEP_ALIVE))
    return OllamaEncoder(base_url, model.strip(), unload_on_exit=unload)
