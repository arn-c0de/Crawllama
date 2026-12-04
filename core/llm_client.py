"""Ollama LLM client with streaming support, retry logic, and hallucination detection."""
import atexit
import json
import logging
import re
import time
from collections import deque
from collections.abc import Callable, Iterator
from typing import Any

import requests
from tenacity import before_sleep_log, retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from core import telemetry
from core.prompt_budget import fit_prompt_to_budget

from .hallu_detect import HallucinationResult, get_detector

#: upper bound for the one retry after reasoning used up the answer budget
_MAX_RETRY_BUDGET = 16384
_THINK_BLOCK = re.compile(r"<think>.*?(?:</think>|$)", re.DOTALL)

logger = logging.getLogger("crawllama")

#: endpoints that load the model into memory and therefore honour keep_alive
_MODEL_ENDPOINTS = frozenset({"generate", "chat", "embeddings", "embed"})
#: how long Ollama keeps the model loaded after the last request (Ollama default: 5m)
DEFAULT_KEEP_ALIVE = "10m"

# Retain one client per used model until it is unloaded, including after a CLI restart.
_pending_unloads: dict[tuple[str, str], "OllamaClient"] = {}


@atexit.register
def _unload_models_at_exit() -> None:
    """Free the VRAM/RAM of models this process used, instead of waiting for keep_alive.

    Opt-in (``unload_on_exit``): another process (e.g. the API server) may be
    using the same model, and unloading would cost it a cold load. Never done
    when keep_alive asks to keep the model (negative) or defers to Ollama (None).
    """
    for client in _pending_unloads.copy().values():
        client.unload()



class OllamaClient:
    """Client for interacting with Ollama LLM."""

    # class-level defaults so instances built without __init__ (tests) still work
    keep_alive: str | int | None = DEFAULT_KEEP_ALIVE
    unload_on_exit = False
    _model_used = False

    @staticmethod
    def _validate_base_url(base_url: str) -> str:
        """Validate the configured Ollama base URL.

        The backend URL is operator-controlled config, but rejecting non-HTTP(S)
        schemes prevents misconfiguration (e.g. file:// / gopher://) from turning
        the LLM channel into an unexpected request sink.
        """
        from urllib.parse import urlparse
        parsed = urlparse(str(base_url))
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(
                f"Invalid Ollama base_url '{base_url}': must be an http(s) URL"
            )
        return str(base_url)

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "qwen3:8b",
        temperature: float = 0.7,
        max_tokens: int = 4096,
        hallu_config: dict[str, Any] | None = None,
        max_retries: int = 3,
        retry_min_wait: int = 1,
        retry_max_wait: int = 10,
        timeout: int = 120,
        max_requests_per_minute: int = 60,
        num_ctx: int = 0,
        think: bool | None = None,
        keep_alive: str | int | None = DEFAULT_KEEP_ALIVE,
        unload_on_exit: bool = False,
    ):
        """
        Initialize Ollama client with retry capabilities.

        Args:
            base_url: Ollama API base URL
            model: Model name
            temperature: Sampling temperature
            max_tokens: Maximum tokens to generate
            hallu_config: Hallucination detection configuration
            max_retries: Maximum number of retry attempts (default: 3)
            retry_min_wait: Minimum wait time between retries in seconds (default: 1)
            retry_max_wait: Maximum wait time between retries in seconds (default: 10)
            timeout: Request timeout in seconds (default: 120)
            max_requests_per_minute: Maximum requests per minute (default: 60)
            num_ctx: Ollama context window size (0 = use model default)
            think: reasoning for final answers on thinking models (qwen3, ...):
                None = model default, True/False = force. Internal decision
                calls (``purpose="decision"``) never think.
            keep_alive: how long Ollama keeps the model loaded after the last
                request ("10m", "30s", seconds as int; 0 = unload right after
                each request, -1 = never). None = Ollama's own setting.
            unload_on_exit: unload the model when the process exits. Ignored
                for a negative or None keep_alive. Off by default because
                other processes may share the loaded model.
        """
        self.base_url = self._validate_base_url(base_url).rstrip("/")
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.max_retries = max_retries
        self.retry_min_wait = retry_min_wait
        self.retry_max_wait = retry_max_wait
        self.timeout = timeout
        self.num_ctx = num_ctx if num_ctx > 0 else 0
        self.think = think
        self._thinking_capable: str | None = None  # "yes" | "no" | "unknown", via /api/show
        self.keep_alive = keep_alive
        self.unload_on_exit = bool(unload_on_exit)
        self._model_used = False

        # Connection pooling: all Ollama calls go through this session
        self.session = requests.Session()

        # Rate limiting setup
        self.max_requests_per_minute = max_requests_per_minute
        self.request_timestamps = deque()
        self.min_request_interval = 60.0 / max_requests_per_minute if max_requests_per_minute > 0 else 0

        # Initialize hallucination detector
        self.hallu_detector = get_detector(hallu_config) if hallu_config else None
        self.hallu_enabled = hallu_config is not None and hallu_config.get("enabled", False)

        logger.info(
            f"Ollama client initialized: {model} @ {base_url} "
            f"(hallu_detection: {self.hallu_enabled}, max_retries: {max_retries}, "
            f"rate_limit: {max_requests_per_minute}/min, num_ctx: {self.num_ctx or 'model default'})"
        )

    def _build_options(self, **kwargs) -> dict:
        """Build Ollama options dict, including num_ctx when configured."""
        options = {
            "temperature": kwargs.get("temperature", self.temperature),
            "num_predict": kwargs.get("max_tokens", self.max_tokens),
        }
        if self.num_ctx > 0:
            options["num_ctx"] = kwargs.get("num_ctx", self.num_ctx)
        return options

    def _preflight_token_check(
        self, prompt: str, system_prompt: str | None = None
    ) -> str:
        """Rough pre-flight check: truncate prompt if it would overflow num_ctx.

        Uses a fast 4-chars-per-token estimate to avoid importing tiktoken
        in the LLM client layer.

        Args:
            prompt: The prompt text
            system_prompt: Optional system prompt

        Returns:
            Possibly truncated prompt
        """
        if self.num_ctx <= 0:
            return prompt  # no limit configured
        return fit_prompt_to_budget(prompt, self.num_ctx, self.max_tokens, system_prompt)

    def _wait_for_rate_limit(self):
        """Enforce rate limiting by waiting if necessary."""
        if self.max_requests_per_minute <= 0:
            return  # No rate limiting
            
        current_time = time.time()
        
        # Remove timestamps older than 1 minute
        while self.request_timestamps and current_time - self.request_timestamps[0] > 60:
            self.request_timestamps.popleft()
        
        # Check if we need to wait
        if len(self.request_timestamps) >= self.max_requests_per_minute:
            # Calculate wait time until oldest request is 1 minute old
            oldest_request = self.request_timestamps[0]
            wait_time = 60 - (current_time - oldest_request)
            if wait_time > 0:
                logger.debug(f"Rate limit reached, waiting {wait_time:.1f}s")
                time.sleep(wait_time)
                # Update current time after waiting
                current_time = time.time()
        
        # Also enforce minimum interval between requests
        if self.request_timestamps and self.min_request_interval > 0:
            last_request = self.request_timestamps[-1]
            time_since_last = current_time - last_request
            if time_since_last < self.min_request_interval:
                wait_time = self.min_request_interval - time_since_last
                logger.debug(f"Enforcing min interval, waiting {wait_time:.2f}s")
                time.sleep(wait_time)
                current_time = time.time()
        
        # Record this request
        self.request_timestamps.append(current_time)

    def _post(
        self,
        endpoint: str,
        payload: dict[str, Any],
        *,
        stream: bool = False,
        timeout: float | None = None,
    ) -> requests.Response:
        """POST *payload* to ``/api/<endpoint>`` and raise on an HTTP error status."""
        if endpoint in _MODEL_ENDPOINTS:
            if self.keep_alive is not None and "keep_alive" not in payload:
                payload = {**payload, "keep_alive": self.keep_alive}
        response = self.session.post(
            f"{self.base_url}/api/{endpoint}",
            json=payload,
            stream=stream,
            timeout=self.timeout if timeout is None else timeout,
        )
        response.raise_for_status()
        if endpoint in _MODEL_ENDPOINTS:
            self._model_used = True
            model_key = (self.base_url, self.model)
            if self._should_unload_at_exit():
                _pending_unloads[model_key] = self
            else:
                _pending_unloads.pop(model_key, None)
        return response

    def _should_unload_at_exit(self) -> bool:
        """Unload at exit only if asked to and keep_alive is finite."""
        if not (self.unload_on_exit and self._model_used) or self.keep_alive is None:
            return False
        keep_alive = str(self.keep_alive).strip()
        return not keep_alive.startswith("-")

    def unload(self) -> bool:
        """Ask Ollama to drop this client's model from memory now. Never raises."""
        try:
            self.session.post(
                f"{self.base_url}/api/generate",
                json={"model": self.model, "keep_alive": 0},
                timeout=5,
            ).raise_for_status()
        except Exception as e:  # noqa: BLE001 - unloading is best effort
            logger.debug("Unloading Ollama model %s failed: %s", self.model, e)
            return False
        _pending_unloads.pop((self.base_url, self.model), None)
        self._model_used = False
        logger.debug("Unloaded Ollama model %s", self.model)
        return True

    def _thinking_capability(self) -> str:
        """Can reasoning be switched off for this model? Asked once.

        ``"yes"``: it reasons and ``think=False`` really turns that off.
        ``"no"``: it does not reason. ``"always"``: it reasons and ignores
        ``think=False`` (thinking-only variants such as qwen3 "thinking-2507"
        then write their reasoning untagged into the response). ``"unknown"``:
        the probe failed. Only ``"yes"`` gets the ``think`` flag and the short
        decision caps.
        """
        if self._thinking_capable is None:
            try:
                info = self._post("show", {"model": self.model}, timeout=10).json()
                caps = info.get("capabilities")
                if not isinstance(caps, list):
                    self._thinking_capable = "unknown"
                elif "thinking" not in caps:
                    self._thinking_capable = "no"
                else:
                    self._thinking_capable = "yes" if self._reasoning_can_be_disabled() else "always"
            except Exception as e:  # noqa: BLE001 - capability probe must never break generation
                logger.debug("Thinking capability probe failed: %s", e)
                self._thinking_capable = "unknown"
            logger.info("Model %s reasoning toggle: %s", self.model, self._thinking_capable)
        return self._thinking_capable

    def _reasoning_can_be_disabled(self) -> bool:
        """One tiny ``think=False`` request: does the model answer without reasoning?"""
        body = {
            "model": self.model, "stream": False, "think": False,
            "prompt": "Reply with exactly one word: OK",
            "options": {"temperature": 0, "num_predict": 8},
        }
        reply = str(self._post("generate", body, timeout=30).json().get("response", ""))
        # "OK" passes; "Okay, let's see ..." is leaked reasoning
        return reply.strip().strip(".!\"'`*").lower() == "ok"

    def _generate_payload(
        self, prompt: str, system_prompt: str | None, stream: bool, *, purpose: str = "answer", **kwargs: Any
    ) -> dict[str, Any]:
        """Request body for ``/api/generate``.

        ``purpose="decision"`` marks short internal calls (routing, tool choice,
        search-term extraction): reasoning off and the caller's small
        ``max_tokens``. When reasoning cannot be switched off (or that is
        unknown) the cap is dropped, so a model that reasons anyway never
        returns a truncated, empty decision.
        """
        capability = self._thinking_capability() if (purpose == "decision" or self.think is not None) else "no"
        if purpose == "decision" and capability in ("unknown", "always"):
            kwargs.pop("max_tokens", None)
        payload: dict[str, Any] = {
            "model": self.model,
            "prompt": prompt,
            "stream": stream,
            "options": self._build_options(**kwargs),
        }
        if capability == "yes":
            if purpose == "decision":
                payload["think"] = False
            elif self.think is not None:
                payload["think"] = self.think
        if system_prompt:
            payload["system"] = system_prompt
        return payload

    def _iter_stream(self, payload: dict[str, Any]) -> Iterator[str]:
        """Yield the text chunks of a streaming ``/api/generate`` call until done."""
        response = self._post("generate", payload, stream=True)
        for line in response.iter_lines():
            if not line:
                continue
            chunk_data = json.loads(line)
            if "response" in chunk_data:
                yield chunk_data["response"]
            if chunk_data.get("done", False):
                break

    def _ensure_connection(self) -> bool:
        """
        Check that Ollama is running and accessible.

        No retry of its own: callers such as generate() already retry, and
        nesting retry layers multiplied the attempts (and waits) when Ollama
        is down.

        Returns:
            True if connected

        Raises:
            requests.RequestException: If Ollama cannot be reached
        """
        response = self.session.get(f"{self.base_url}/api/tags", timeout=5)
        response.raise_for_status()
        logger.debug("Ollama connection successful")
        return True

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        retry=retry_if_exception_type((requests.RequestException, ConnectionError)),
        before_sleep=before_sleep_log(logger, logging.WARNING),
        reraise=True
    )
    def generate(
        self,
        prompt: str,
        stream: bool = False,
        system_prompt: str | None = None,
        **kwargs: Any
    ) -> str:
        """
        Generate completion from prompt with automatic retry on failure.

        Args:
            prompt: Input prompt
            stream: Whether to stream response
            system_prompt: Optional system prompt
            **kwargs: Additional parameters

        Returns:
            Generated text

        Raises:
            ConnectionError: If Ollama is not accessible after retries
            requests.RequestException: If request fails after retries
        """
        # Apply rate limiting
        self._wait_for_rate_limit()

        # Pre-flight token check
        prompt = self._preflight_token_check(prompt, system_prompt)

        self._ensure_connection()  # raises; retried by generate()'s retry

        purpose = kwargs.pop("purpose", "answer")
        payload = self._generate_payload(prompt, system_prompt, stream, purpose=purpose, **kwargs)

        if stream:
            generated_text = self._stream_generate(payload)
        else:
            started_ns = time.monotonic_ns()
            result = self._post("generate", payload).json()
            generated_text = result.get("response", "")
            if self._reasoning_used_up_budget(result, generated_text, purpose):
                # A reasoning model spent the whole num_predict on thinking and
                # wrote no answer: retry once with a larger budget instead of
                # returning an empty string (shown as "an error occurred").
                budget = int(payload["options"].get("num_predict") or self.max_tokens or 4096)
                payload["options"]["num_predict"] = min(budget * 2, _MAX_RETRY_BUDGET)
                logger.warning("Reasoning used the whole budget (%d tokens) - retrying with %d",
                               budget, payload["options"]["num_predict"])
                telemetry.emit_llm(
                    provider="ollama", request_model=self.model, response_model=result.get("model"),
                    input_tokens=result.get("prompt_eval_count"), output_tokens=result.get("eval_count"),
                    finish_reason=result.get("done_reason"), token_source="provider",  # nosec B106
                    duration_ns=time.monotonic_ns() - started_ns,
                )
                started_ns = time.monotonic_ns()
                result = self._post("generate", payload).json()
                generated_text = result.get("response", "")
            # Capture provider-reported usage before discarding the raw JSON.
            # No-op unless an arena telemetry sink is installed; never affects
            # the returned text.
            telemetry.emit_llm(
                provider="ollama",
                request_model=self.model,
                response_model=result.get("model"),
                input_tokens=result.get("prompt_eval_count"),
                output_tokens=result.get("eval_count"),
                finish_reason=result.get("done_reason"),
                token_source="provider",  # nosec B106 - provenance label, not a credential
                duration_ns=time.monotonic_ns() - started_ns,
            )

        if purpose == "decision" and "<think>" in generated_text:
            # reasoning that leaked into the text (older Ollama) is not part of a decision
            generated_text = _THINK_BLOCK.sub("", generated_text).strip()

        # Hallucination detection (final answers only; never on routing decisions)
        if self.hallu_enabled and generated_text and purpose == "answer":
            hallu_result = self._check_hallucination(generated_text, prompt, system_prompt)
            if hallu_result.is_hallucination and hallu_result.risk_level == "high":
                logger.warning(f"High hallucination risk detected (score: {hallu_result.confidence_score:.2f})")
                # Optionally modify or flag the response
                generated_text += f"\n\n⚠️ [Quality Warning: Response may contain inaccuracies - confidence: {hallu_result.confidence_score:.2f}]"

        return generated_text

    @staticmethod
    def _reasoning_used_up_budget(result: dict[str, Any], text: str, purpose: str) -> bool:
        """True if an answer came back empty because thinking hit the token limit."""
        return (
            purpose == "answer"
            and not text.strip()
            and result.get("done_reason") == "length"
            and bool(result.get("thinking"))
        )

    def _stream_generate(self, payload: dict[str, Any]) -> str:
        """
        Stream generation and collect full response.

        Args:
            payload: Request payload

        Returns:
            Complete generated text
        """
        try:
            return "".join(self._iter_stream(payload))
        except requests.RequestException as e:
            logger.error(f"Streaming failed: {e}")
            raise

    def stream_generate(
        self,
        prompt: str,
        system_prompt: str | None = None,
        callback: Callable[[str], None] | None = None,
        **kwargs: Any
    ) -> Iterator[str]:
        """
        Stream generation with callback support.

        Args:
            prompt: Input prompt
            system_prompt: Optional system prompt
            callback: Optional callback for each chunk
            **kwargs: Additional parameters

        Yields:
            Text chunks
        """
        self._wait_for_rate_limit()
        self._ensure_connection()  # raises if Ollama is unreachable

        prompt = self._preflight_token_check(prompt, system_prompt)

        payload = self._generate_payload(prompt, system_prompt, True, **kwargs)

        try:
            for text in self._iter_stream(payload):
                if callback:
                    callback(text)
                yield text

        except requests.RequestException as e:
            logger.error(f"Streaming failed: {e}")
            raise

    def chat(
        self,
        messages: list,
        stream: bool = False,
        **kwargs: Any
    ) -> str:
        """
        Chat completion with message history.

        Args:
            messages: List of message dicts with 'role' and 'content'
            stream: Whether to stream response
            **kwargs: Additional parameters

        Returns:
            Assistant response
        """
        # Apply rate limiting
        self._wait_for_rate_limit()

        self._ensure_connection()  # raises if Ollama is unreachable

        payload = {
            "model": self.model,
            "messages": messages,
            # Always one JSON reply: chat() returns the whole text anyway, and
            # with stream=True Ollama answers NDJSON lines that .json() rejects.
            "stream": False,
            "options": self._build_options(**kwargs),
        }

        try:
            result = self._post("chat", payload).json()
            return result.get("message", {}).get("content", "")

        except requests.RequestException as e:
            logger.error(f"Chat failed: {e}")
            raise

    def get_embeddings(self, text: str) -> list:
        """
        Get embeddings for text.

        Args:
            text: Input text

        Returns:
            Embedding vector
        """
        self._ensure_connection()  # raises if Ollama is unreachable

        try:
            result = self._post("embeddings", {"model": self.model, "prompt": text}, timeout=30).json()
            return result.get("embedding", [])

        except requests.RequestException as e:
            logger.error(f"Embeddings failed: {e}")
            raise

    def _check_hallucination(self, response: str, prompt: str, system_prompt: str | None = None) -> HallucinationResult:
        """
        Check response for hallucinations.
        
        Args:
            response: Generated response
            prompt: Original prompt
            system_prompt: System prompt (if any)
            
        Returns:
            HallucinationResult
        """
        if not self.hallu_detector:
            # Return dummy result if detector not initialized
            from .hallu_detect import HallucinationResult
            return HallucinationResult(
                is_hallucination=False,
                confidence_score=0.0,
                risk_level="disabled",
                violations=[],
                context_alignment=1.0,
                fact_check_results=[],
                quality_metrics={},
                processing_time=0.0
            )
            
        # Combine prompt and system prompt as context
        context = f"{system_prompt}\n\n{prompt}" if system_prompt else prompt
        
        return self.hallu_detector.detect(response, context, {
            "model": self.model,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens
        })

    def get_hallucination_stats(self) -> dict[str, Any]:
        """Get hallucination detection statistics."""
        if self.hallu_detector:
            return self.hallu_detector.get_statistics()
        return {}

    def enable_hallucination_detection(self, config: dict[str, Any] | None = None):
        """Enable hallucination detection with optional configuration."""
        if config is None:
            config = {"enabled": True}
        else:
            config["enabled"] = True
            
        self.hallu_detector = get_detector(config)
        self.hallu_enabled = True
        logger.info("Hallucination detection enabled")

    def disable_hallucination_detection(self):
        """Disable hallucination detection."""
        self.hallu_enabled = False
        logger.info("Hallucination detection disabled")
