"""Ollama LLM client with streaming support, retry logic, and hallucination detection."""
import atexit
import logging
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future, wait
from contextlib import closing, contextmanager
from threading import BoundedSemaphore, Lock, Thread
from typing import Any

import requests
from tenacity import Retrying, retry_if_exception, stop_after_attempt, wait_exponential

from core import live_draft, telemetry
from core.model_registry import DEFAULT_OLLAMA_BASE_URL, DEFAULT_OLLAMA_MODEL
from core.ollama_http import (
    OllamaSession,
    check_status,
    iter_reply_lines,
    json_object,
    normalize_base_url,
    retryable,
    unload_model,
)
from core.ollama_response import (
    chat_text,
    decision_text,
    embedding_vector,
    generate_text,
    iter_generate_chunks,
    retry_budget,
)
from core.prompt_budget import fit_messages_to_budget, fit_prompt_to_budget
from utils.tokens import CHARS_PER_TOKEN

from .hallu_detect import HallucinationResult, get_detector

logger = logging.getLogger("crawllama")

#: endpoints that load the model into memory and therefore honour keep_alive
_MODEL_ENDPOINTS = frozenset({"generate", "chat", "embeddings", "embed"})
#: how long Ollama keeps the model loaded after the last request (Ollama default: 5m)
DEFAULT_KEEP_ALIVE = "10m"
#: how often a live listener may abort a call that has not been answered yet
_LISTENER_INTERVAL = 0.2
# A cancelled chat may leave a provider call waiting for response headers.
_header_wait_slots = BoundedSemaphore(4)


@contextmanager
def _log_request_errors(label: str) -> Iterator[None]:
    """Log the failure type without including provider response data."""
    try:
        yield
    except requests.RequestException as e:
        logger.error("%s failed (%s)", label, type(e).__name__)
        raise


# Keep only model addresses across restarts. Retired clients and their pools
# must be collectable even when an unload is pending until process exit.
_pending_unloads: dict[tuple[str, str], None] = {}
_unload_lock = Lock()


@atexit.register
def _unload_models_at_exit() -> None:
    """Free the VRAM/RAM of models this process used, instead of waiting for keep_alive.

    Opt-in (``unload_on_exit``): another process (e.g. the API server) may be
    using the same model, and unloading would cost it a cold load. Never done
    when keep_alive asks to keep the model (negative) or defers to Ollama (None).
    """
    with _unload_lock:
        pending = tuple(_pending_unloads)
        _pending_unloads.clear()
    if not pending:
        return
    with OllamaSession() as session:
        for base_url, model in pending:
            try:
                unload_model(session.post, base_url, model, timeout=5)
            except Exception as exc:
                logger.debug("Ollama exit unload failed (%s)", type(exc).__name__)


class OllamaClient:
    """Client for interacting with Ollama LLM."""

    # class-level defaults so instances built without __init__ (tests) still work
    keep_alive: str | int | None = DEFAULT_KEEP_ALIVE
    unload_on_exit = False
    _model_used = False
    max_retries = 3
    retry_min_wait = 2
    retry_max_wait = 10

    seed: int | None = None  # sampling seed; None = random

    def __init__(
        self,
        base_url: str = DEFAULT_OLLAMA_BASE_URL,
        model: str = DEFAULT_OLLAMA_MODEL,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        hallu_config: dict[str, Any] | None = None,
        max_retries: int = 3,
        retry_min_wait: int = 2,
        retry_max_wait: int = 10,
        timeout: int = 120,
        max_requests_per_minute: int = 60,
        num_ctx: int = 0,
        seed: int | None = None,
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
            max_retries: Maximum number of generate() attempts (default: 3)
            retry_min_wait: Minimum wait time between retries in seconds (default: 2)
            retry_max_wait: Maximum wait time between retries in seconds (default: 10)
            timeout: Request timeout in seconds (default: 120)
            max_requests_per_minute: Maximum requests per minute (default: 60)
            num_ctx: Ollama context window size (0 = use model default)
            seed: sampling seed for repeatable answers (None = random)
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
        self.base_url = normalize_base_url(base_url)
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.max_retries = max_retries
        self.retry_min_wait = retry_min_wait
        self.retry_max_wait = retry_max_wait
        self.timeout = timeout
        self.num_ctx = num_ctx if num_ctx > 0 else 0
        self.seed = seed
        self.think = think
        self._thinking_capable: str | None = None  # "yes" | "no" | "unknown", via /api/show
        self.keep_alive = keep_alive
        self.unload_on_exit = bool(unload_on_exit)
        self._model_used = False

        # Connection pooling: all Ollama calls go through this session
        self.session = OllamaSession()

        # Rate limiting setup
        self.max_requests_per_minute = max_requests_per_minute
        self._rate_lock = Lock()
        self._next_request_at = 0.0
        self.min_request_interval = 60.0 / max_requests_per_minute if max_requests_per_minute > 0 else 0

        # Initialize hallucination detector
        self.hallu_detector = get_detector(hallu_config) if hallu_config else None
        self.hallu_enabled = hallu_config is not None and hallu_config.get("enabled", False)

        logger.info(
            f"Ollama client initialized: {model} "
            f"(hallu_detection: {self.hallu_enabled}, max_retries: {max_retries}, "
            f"rate_limit: {max_requests_per_minute}/min, num_ctx: {self.num_ctx or 'model default'})"
        )

    def close(self) -> None:
        """Release pooled connections without changing the model retention policy."""
        self.session.close()

    def _build_options(self, **kwargs) -> dict:
        """Build Ollama options dict, including num_ctx when configured."""
        options = {
            "temperature": kwargs.get("temperature", self.temperature),
            "num_predict": kwargs.get("max_tokens", self.max_tokens),
        }
        window = kwargs.get("num_ctx", self.num_ctx)
        if window and window > 0:
            options["num_ctx"] = window
        if self.seed is not None:
            options["seed"] = self.seed
        return options

    def _wait_for_rate_limit(self) -> None:
        """Reserve evenly spaced start times without blocking other callers on sleep."""
        if self.max_requests_per_minute <= 0:
            return

        with self._rate_lock:
            now = time.monotonic()
            slot = max(now, self._next_request_at)
            self._next_request_at = slot + self.min_request_interval

        if slot > now:
            time.sleep(slot - now)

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
        try:
            check_status(response)
        except requests.HTTPError:
            response.close()
            raise
        if endpoint in _MODEL_ENDPOINTS:
            self._model_used = True
            model_key = (self.base_url, self.model)
            with _unload_lock:
                if self._should_unload_at_exit():
                    _pending_unloads[model_key] = None
                else:
                    _pending_unloads.pop(model_key, None)
        return response

    def _post_json(
        self, endpoint: str, payload: dict[str, Any], *, timeout: float | None = None
    ) -> dict[str, Any]:
        """Release the response even when decoding fails."""
        with closing(self._post(endpoint, payload, timeout=timeout)) as response:
            return json_object(response)

    def _should_unload_at_exit(self) -> bool:
        """Unload at exit only if asked to and keep_alive is finite."""
        if not (self.unload_on_exit and self._model_used) or self.keep_alive is None:
            return False
        keep_alive = str(self.keep_alive).strip()
        return not keep_alive.startswith("-")

    def unload(self) -> bool:
        """Ask Ollama to drop this client's model from memory now. Never raises."""
        try:
            unload_model(self.session.post, self.base_url, self.model, timeout=5)
        except Exception as e:  # noqa: BLE001 - unloading is best effort
            logger.debug("Unloading Ollama model %s failed: %s", self.model, type(e).__name__)
            return False
        with _unload_lock:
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
                info = self._post_json("show", {"model": self.model}, timeout=10)
                caps = info.get("capabilities")
                if not isinstance(caps, list):
                    self._thinking_capable = "unknown"
                elif "thinking" not in caps:
                    self._thinking_capable = "no"
                else:
                    self._thinking_capable = "yes" if self._reasoning_can_be_disabled() else "always"
            except Exception as e:  # noqa: BLE001 - capability probe must never break generation
                logger.debug("Thinking capability probe failed: %s", type(e).__name__)
                self._thinking_capable = "unknown"
            logger.info("Model %s reasoning toggle: %s", self.model, self._thinking_capable)
        return self._thinking_capable

    def _reasoning_can_be_disabled(self) -> bool:
        """One tiny ``think=False`` request: does the model answer without reasoning?"""
        body = {
            "model": self.model, "stream": False, "think": False,
            "prompt": "Reply with exactly one word: OK",
            # same window as the real requests: another num_ctx makes Ollama
            # reload the model for this probe and once more afterwards
            "options": self._build_options(temperature=0, max_tokens=8),
        }
        reply = generate_text(self._post_json("generate", body, timeout=30))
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
        # Resolve the decision cap before reserving space for the response.
        options = self._build_options(**kwargs)
        payload: dict[str, Any] = {
            "model": self.model,
            "prompt": self._fit_prompt(prompt, system_prompt, options),
            "stream": stream,
            "options": options,
        }
        if capability == "yes":
            if purpose == "decision":
                payload["think"] = False
            elif self.think is not None:
                payload["think"] = self.think
        if system_prompt:
            payload["system"] = system_prompt
        return payload

    @staticmethod
    def _fit_prompt(prompt: str, system_prompt: str | None, options: dict[str, Any]) -> str:
        """Fit the prompt after resolving model-specific generation options."""
        window = options.get("num_ctx")
        limit = options.get("num_predict")
        if not window or limit is None:
            return prompt
        return fit_prompt_to_budget(prompt, window, limit, system_prompt)

    def _iter_stream(self, payload: dict[str, Any]) -> Iterator[str]:
        """Yield the text chunks of a streaming ``/api/generate`` call until done."""
        started_ns = time.monotonic_ns()
        with closing(self._post("generate", payload, stream=True)) as response:
            for reply, text in iter_generate_chunks(iter_reply_lines(response)):
                if reply.get("done"):
                    self._emit_usage(reply, started_ns)
                if "response" in reply:
                    yield text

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
        response = self.session.get(f"{self.base_url}/api/tags", timeout=5, stream=True)
        with closing(response):
            check_status(response)
        logger.debug("Ollama connection successful")
        return True

    def _retrying(self) -> Retrying:
        """Retry policy for generate(), built from this client's retry settings."""
        return Retrying(
            stop=stop_after_attempt(max(1, int(self.max_retries))),
            wait=wait_exponential(multiplier=1, min=self.retry_min_wait, max=self.retry_max_wait),
            retry=retry_if_exception(retryable),
            before_sleep=lambda state: logger.warning("Retrying Ollama request after attempt %d", state.attempt_number),
            reraise=True,
        )

    def _emit_usage(self, result: dict[str, Any], started_ns: int) -> None:
        """Report provider-reported token usage of one /api/generate reply.

        No-op unless an arena telemetry sink is installed.
        """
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
        return self._retrying()(self._generate_once, prompt, stream, system_prompt, **kwargs)

    def _generate_once(
        self,
        prompt: str,
        stream: bool = False,
        system_prompt: str | None = None,
        **kwargs: Any
    ) -> str:
        """One generate() attempt (no retry)."""
        purpose = kwargs.pop("purpose", "answer")
        payload = self._prepare_generation(prompt, system_prompt, stream, purpose=purpose, **kwargs)
        # Internal calls are marked as decisions or bring their own system prompt.
        visible = purpose == "answer" and not system_prompt and not self._may_withhold_answers()

        def call() -> tuple[dict[str, Any], str]:
            if stream and live_draft.current() is None:
                return self._stream_reply(payload)
            return self._post_generate(payload, visible=visible)

        result, text = call()
        if self._reasoning_used_up_budget(result, text, purpose):
            retry = self._retry_payload(payload, prompt)
            if retry is not None:
                payload = retry
                self._wait_for_rate_limit()
                _, text = call()

        if purpose == "decision":
            return decision_text(text)
        if purpose == "answer" and self.hallu_enabled and text:
            return self._review_answer(text, payload["prompt"], system_prompt)
        return text

    def _prepare_generation(
        self, prompt: str, system_prompt: str | None, stream: bool, **kwargs: Any
    ) -> dict[str, Any]:
        """Run the same admission and budgeting checks for both streaming interfaces."""
        self._wait_for_rate_limit()
        self._ensure_connection()
        return self._generate_payload(prompt, system_prompt, stream, **kwargs)

    def _retry_payload(self, payload: dict[str, Any], original_prompt: str) -> dict[str, Any] | None:
        """Refit the original prompt once when reasoning exhausted the answer budget."""
        options = payload["options"]
        budget = int(options.get("num_predict") or self.max_tokens or 4096)
        increased = retry_budget(budget)
        if window := options.get("num_ctx"):
            # Keep system instructions and at least the last 32 prompt tokens.
            required = len(payload.get("system", "")) + min(len(original_prompt), 32 * CHARS_PER_TOKEN)
            increased = min(increased, window - (required + CHARS_PER_TOKEN - 1) // CHARS_PER_TOKEN)
        if increased <= budget:
            return None
        logger.warning("Reasoning used the whole budget (%d tokens) - retrying with %d", budget, increased)
        options = {**options, "num_predict": increased}
        prompt = self._fit_prompt(original_prompt, payload.get("system"), options)
        return {**payload, "options": options, "prompt": prompt}

    def _review_answer(self, text: str, prompt: str, system_prompt: str | None) -> str:
        result = self._check_hallucination(text, prompt, system_prompt)
        if not result.is_hallucination or result.risk_level != "high":
            return text
        score = result.confidence_score
        mode = self.hallu_detector.config.get("warning_mode", "flag_response")
        if mode == "silent":
            return text
        logger.warning("High hallucination risk detected (score: %.2f)", score)
        if mode == "log":
            return text
        if mode == "block":
            return "⚠️ The answer was withheld: the hallucination check rated it as high risk."
        return f"{text}\n\n⚠️ [Quality Warning: Response may contain inaccuracies - confidence: {score:.2f}]"

    def _may_withhold_answers(self) -> bool:
        """In ``block`` mode nobody may see an answer before it was checked."""
        return bool(self.hallu_enabled) and self.hallu_detector.config.get("warning_mode") == "block"

    def _post_generate(self, payload: dict[str, Any], *, visible: bool = False) -> tuple[dict[str, Any], str]:
        """One generate call: the raw reply and its text, streamed only to a live listener."""
        listener = live_draft.current()
        if listener is not None:
            with _log_request_errors("Streaming"):
                return self._watched_generate({**payload, "stream": True}, listener, visible)
        started_ns = time.monotonic_ns()
        result = self._post_json("generate", payload)
        text = generate_text(result)
        self._emit_usage(result, started_ns)
        return result, text

    def _post_interruptibly(self, payload: dict[str, Any], listener: live_draft.Listener) -> requests.Response:
        """Start a streamed call without blocking until Ollama has loaded the model.

        When the listener aborts the wait, the reply is closed as soon as it
        arrives, and Ollama then stops generating.
        """
        reply: Future[requests.Response] = Future()
        slots = _header_wait_slots

        def send() -> None:
            try:
                reply.set_result(self._post("generate", payload, stream=True))
            except BaseException as exc:  # noqa: BLE001 - raised again in the waiting thread
                reply.set_exception(exc)
            finally:
                slots.release()

        def discard(done: Future[requests.Response]) -> None:
            if done.exception() is None:
                done.result().close()

        while not slots.acquire(timeout=_LISTENER_INTERVAL):
            listener("waiting", "")
        try:
            Thread(target=send, name="ollama-request", daemon=True).start()
        except BaseException:
            slots.release()
            raise
        try:
            while not wait([reply], timeout=_LISTENER_INTERVAL).done:
                listener("waiting", "")
        except BaseException:
            reply.add_done_callback(discard)
            raise
        return reply.result()

    def _watched_generate(
        self, payload: dict[str, Any], listener: live_draft.Listener, visible: bool
    ) -> tuple[dict[str, Any], str]:
        """Collect a streamed reply; a listener that raises closes the connection, which stops Ollama."""
        started_ns = time.monotonic_ns()
        parts: list[str] = []
        reply: dict[str, Any] = {}
        thinking = False
        listener("start" if visible else "tick", "")
        with closing(self._post_interruptibly(payload, listener)) as response:
            for reply, text in iter_generate_chunks(iter_reply_lines(response)):
                thinking = thinking or bool(reply.get("thinking"))
                parts.append(text)
                if not visible or not (text or reply.get("thinking")):
                    listener("tick", "")
                else:
                    listener("text" if text else "thinking", text)
        self._emit_usage(reply, started_ns)
        return {**reply, "thinking": thinking}, "".join(parts)

    @staticmethod
    def _reasoning_used_up_budget(result: dict[str, Any], text: str, purpose: str) -> bool:
        """True if an answer came back empty because thinking hit the token limit."""
        return (
            purpose == "answer"
            and not text.strip()
            and result.get("done_reason") == "length"
            and bool(result.get("thinking"))
        )

    def _stream_reply(self, payload: dict[str, Any]) -> tuple[dict[str, Any], str]:
        """Collect a streamed reply: the final frame, with ``thinking`` set if the model reasoned, and the text."""
        started_ns = time.monotonic_ns()
        parts: list[str] = []
        reply: dict[str, Any] = {}
        thinking = False
        with _log_request_errors("Streaming"), closing(self._post("generate", payload, stream=True)) as response:
            for reply, text in iter_generate_chunks(iter_reply_lines(response)):
                thinking = thinking or bool(reply.get("thinking"))
                parts.append(text)
        self._emit_usage(reply, started_ns)
        return {**reply, "thinking": thinking}, "".join(parts)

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
        payload = self._prepare_generation(prompt, system_prompt, True, **kwargs)

        if kwargs.get("purpose") == "decision":
            # Tags may span frames. Only expose the completed routing decision.
            text = decision_text(self._stream_reply(payload)[1])
            if text:
                if callback:
                    callback(text)
                yield text
            return

        with _log_request_errors("Streaming"), closing(self._iter_stream(payload)) as chunks:
            for text in chunks:
                if callback:
                    callback(text)
                yield text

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

        options = self._build_options(**kwargs)
        payload = {
            "model": self.model,
            "messages": fit_messages_to_budget(
                messages, options.get("num_ctx", 0), options["num_predict"] or 0
            ),
            # Always one JSON reply: chat() returns the whole text anyway, and
            # with stream=True Ollama answers NDJSON lines that .json() rejects.
            "stream": False,
            "options": options,
        }

        with _log_request_errors("Chat"):
            started_ns = time.monotonic_ns()
            result = self._post_json("chat", payload)
            text = chat_text(result)
            self._emit_usage(result, started_ns)
            return text

    def get_embeddings(self, text: str) -> list[float]:
        """
        Get embeddings for text.

        Args:
            text: Input text

        Returns:
            Embedding vector
        """
        self._ensure_connection()  # raises if Ollama is unreachable

        with _log_request_errors("Embeddings"):
            result = self._post_json("embeddings", {"model": self.model, "prompt": text}, timeout=30)
            return embedding_vector(result)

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
            return HallucinationResult.disabled()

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
        # Copy: the caller's dict must not be modified
        config = {**(config or {}), "enabled": True}

        self.hallu_detector = get_detector(config)
        self.hallu_enabled = True
        logger.info("Hallucination detection enabled")

    def disable_hallucination_detection(self):
        """Disable hallucination detection."""
        self.hallu_enabled = False
        logger.info("Hallucination detection disabled")
