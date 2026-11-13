"""Judge backends: turn an endpoint into the ``complete(prompt) -> str`` callable
that :class:`arena.scoring.judge.Judge` expects.

Only an OpenAI-compatible chat endpoint is provided, which covers the local
B1G llama.cpp server (``http://127.0.0.1:8081/v1``) as well as vLLM/LM Studio.
Standard library only; no API key is sent unless one is given explicitly.
"""

from __future__ import annotations

import json
import urllib.request
from collections.abc import Callable

DEFAULT_JUDGE_URL = "http://127.0.0.1:8081/v1"


class JudgeBackendError(RuntimeError):
    """The judge endpoint was unreachable or returned an unusable response."""


def openai_compat_completion(
    base_url: str = DEFAULT_JUDGE_URL,
    *,
    model: str = "default",
    timeout: float = 300.0,
    max_tokens: int = 400,
    api_key: str | None = None,
) -> Callable[[str], str]:
    """Return a deterministic (temperature 0, thinking off) completion function."""
    url = base_url.rstrip("/") + "/chat/completions"
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"judge url must be http(s): {base_url!r}")

    def complete(prompt: str) -> str:
        body = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
            "max_tokens": max_tokens,
            # Qwen3-style servers: a JSON verdict needs no reasoning trace
            "chat_template_kwargs": {"enable_thinking": False},
        }
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310 - scheme checked above
                data = json.loads(resp.read().decode("utf-8"))
        except (OSError, ValueError) as exc:
            raise JudgeBackendError(f"judge request to {url} failed: {exc}") from exc
        try:
            return str(data["choices"][0]["message"]["content"] or "")
        except (KeyError, IndexError, TypeError) as exc:
            raise JudgeBackendError(f"unexpected judge response shape: {str(data)[:200]}") from exc

    return complete
