"""The interface the agents use on an LLM client, whichever provider is behind it.

``OllamaClient`` and the cloud clients share no base class. They are
interchangeable only through the members named here, so code that receives a
client should annotate it as :class:`LLMClient` and use nothing else without a
``getattr`` check (``unload``, ``enable_hallucination_detection`` and
``_ensure_connection`` exist on the Ollama client only).
"""
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class LLMClient(Protocol):
    """Text generation with one configured model."""

    #: model name as sent to the provider
    model: str

    def generate(self, prompt: str, *, system_prompt: str | None = None, **kwargs: Any) -> str:
        """Return the model's answer to ``prompt``.

        ``system_prompt`` is keyword-only here because the clients disagree on
        its position. Options every client accepts as keywords:

        - ``stream``: publish the answer while it is written. Only the Ollama
          client streams; the cloud clients ignore the flag.
        - ``purpose``: ``"decision"`` marks a short internal call (no
          reasoning, no answer review); the default is a final answer.
        - ``max_tokens``, ``temperature``: override the client's defaults.
        """
        ...

    def close(self) -> None:
        """Release the HTTP transport. The client must not be used afterwards."""
        ...
