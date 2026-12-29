"""Token management and context handling for LLMs."""
import logging
from dataclasses import dataclass
from typing import Any

from core.model_registry import get_model_context_window
from core.prompt_budget import default_response_reserve, truncate_middle
from utils.text_cleaner import get_text_cleaner
from utils.tokens import CHARS_PER_TOKEN

logger = logging.getLogger("crawllama")

# Formatting tokens of an assembled prompt (newlines, **Context:**, ...)
_PROMPT_FORMAT_OVERHEAD = 20
# Sections without an explicit priority sort last
_DEFAULT_SECTION_PRIORITY = 99


@dataclass
class TokenBudget:
    """Token budget allocation for a prompt."""

    total_window: int
    response_reserved: int
    system_prompt: int
    user_query: int
    context_available: int  # What remains for context sections

    @property
    def prompt_budget(self) -> int:
        """Total tokens available for the prompt (window minus response)."""
        return self.total_window - self.response_reserved


class ContextManager:
    """Manages context window and token limits with accurate token counting."""

    def __init__(
        self,
        max_tokens: int = 16000,
        model_name: str = "gpt-3.5-turbo",
        model_context_window: int = 0,
        response_tokens: int = 0,
        provider: str = "ollama",
    ):
        """
        Initialize context manager.

        Args:
            max_tokens: Legacy max-tokens cap (used as upper bound for context)
            model_name: Model name for tokenizer selection
            model_context_window: Explicit context window override (0 = auto)
            response_tokens: Tokens to reserve for the LLM response (0 = auto)
            provider: LLM provider name for model registry lookup
        """
        self.max_tokens = max_tokens
        self.model_name = model_name

        # Use TextCleaner for all text operations
        self.text_cleaner = get_text_cleaner(model_name)

        # Resolve actual model context window
        self.model_context_window = get_model_context_window(
            model_name, provider, model_context_window if model_context_window > 0 else None
        )

        # Response token reservation (default: 20% of window, min 256, capped to window)
        if response_tokens > 0:
            self.response_tokens = min(response_tokens, self.model_context_window)
        else:
            self.response_tokens = default_response_reserve(self.model_context_window, max_tokens)
            if self.response_tokens >= self.model_context_window:
                self.response_tokens = self.model_context_window // 2

        # Total tokens available for the entire prompt (everything except response)
        self.prompt_budget = max(0, self.model_context_window - self.response_tokens)

        logger.info(
            "Context manager: window=%d, response_reserved=%d, prompt_budget=%d, model=%s",
            self.model_context_window, self.response_tokens, self.prompt_budget, model_name,
        )

    def estimate_tokens(self, text: str) -> int:
        """
        Estimate token count for text using tiktoken or fallback.

        Args:
            text: Input text

        Returns:
            Accurate token count (if tiktoken available) or estimated count
        """
        return self.text_cleaner.estimate_tokens(text)

    def truncate(self, text: str, max_tokens: int | None = None) -> str:
        """
        Truncate text to fit within token limit.

        Args:
            text: Text to truncate
            max_tokens: Max tokens (uses instance max if not specified)

        Returns:
            Truncated text
        """
        if max_tokens is None:
            max_tokens = self.max_tokens

        return self.text_cleaner.truncate_by_tokens(text, max_tokens)

    def split_into_chunks(
        self,
        text: str,
        chunk_size: int = 500,
        overlap: int = 50
    ) -> list[str]:
        """
        Split text into overlapping chunks.

        Args:
            text: Text to split
            chunk_size: Size of each chunk in tokens
            overlap: Overlap between chunks in tokens

        Returns:
            List of text chunks
        """
        if chunk_size <= 0 or overlap < 0:
            raise ValueError("Chunk size must be positive and overlap non-negative")
        chunk_chars = chunk_size * CHARS_PER_TOKEN
        overlap_chars = overlap * CHARS_PER_TOKEN
        chunks = []
        start = 0
        while start < len(text):
            chunk = text[start:start + chunk_chars]
            if self.estimate_tokens(chunk) > chunk_size:
                chunk = self._fit_rendered(chunk, chunk_size)
                # Even one Unicode character can require several tokens.
                chunk = chunk or text[start]
            if start + len(chunk) < len(text):
                boundary = max(chunk.rfind(mark) for mark in ".?!") + 1
                if boundary > len(chunk) // 2:
                    chunk = chunk[:boundary]
            if stripped := chunk.strip():
                chunks.append(stripped)
            end = start + len(chunk)
            if end >= len(text):
                break
            # Bound duplication even for early sentence breaks and huge overlap.
            start = end - min(overlap_chars, len(chunk) // 2)
        return chunks

    def _fit_rendered(self, text: str, budget: int, *, prefix: str = "", suffix: str = "", middle: bool = False) -> str:
        """Find a fitting character count, measuring formatting and text together."""
        low, high = 1, len(text)
        best = ""
        while low <= high:
            size = (low + high) // 2
            part = truncate_middle(text, size) if middle else text[:size]
            candidate = prefix + part + suffix
            if self.estimate_tokens(candidate) <= budget:
                best = candidate
                low = size + 1
            else:
                high = size - 1
        return best

    def fits_in_context(self, text: str, max_tokens: int | None = None) -> bool:
        """
        Check if text fits within token limit.

        Args:
            text: Text to check
            max_tokens: Max tokens (uses instance max if not specified)

        Returns:
            True if fits, False otherwise
        """
        if max_tokens is None:
            max_tokens = self.max_tokens

        return self.estimate_tokens(text) <= max_tokens

    # ------------------------------------------------------------------
    # Budget-aware prompt building
    # ------------------------------------------------------------------

    def allocate_budget(
        self,
        system_prompt: str,
        user_query: str,
        max_context_tokens: int = 0,
    ) -> TokenBudget:
        """Allocate token budget with priority-based reservation.

        Priority (highest first):
          1. Response tokens (reserved, not part of prompt)
          2. User query
          3. System prompt
          4. Context (gets whatever remains, capped by *max_context_tokens*)

        Args:
            system_prompt: The system prompt text
            user_query: The user's query text
            max_context_tokens: Optional hard cap on context tokens

        Returns:
            TokenBudget describing the allocation
        """
        system_tokens = self.estimate_tokens(system_prompt)
        query_tokens = self.estimate_tokens(user_query)
        context_available = max(
            0, self.prompt_budget - system_tokens - query_tokens - _PROMPT_FORMAT_OVERHEAD
        )

        if max_context_tokens > 0:
            context_available = min(context_available, max_context_tokens)

        budget = TokenBudget(
            total_window=self.model_context_window,
            response_reserved=self.response_tokens,
            system_prompt=system_tokens,
            user_query=query_tokens,
            context_available=context_available,
        )

        if context_available <= 0:
            logger.warning(
                "No token budget for context! system=%d, query=%d, prompt_budget=%d",
                system_tokens, query_tokens, self.prompt_budget,
            )

        return budget

    def build_prompt(
        self,
        system_prompt: str,
        user_query: str,
        context: str | None = None,
        max_context_tokens: int = 4000,
    ) -> str:
        """Build complete prompt with budget-aware truncation.

        The method signature is unchanged for backward compatibility.
        Internally it now uses :meth:`allocate_budget` to guarantee the
        total prompt fits within ``prompt_budget`` (= model window minus
        response reservation).

        Args:
            system_prompt: System instructions
            user_query: User's question
            context: Optional context information
            max_context_tokens: Max tokens for the context section

        Returns:
            Complete prompt string
        """
        budget = self.allocate_budget(system_prompt, user_query, max_context_tokens)

        context_budget = budget.context_available
        if context and context_budget <= 0:
            logger.warning("Context dropped entirely - no budget remaining")

        full_prompt = self._assemble_prompt(system_prompt, user_query, context, context_budget)

        # Final safety check. Shrink the CONTEXT first: truncating the whole
        # prompt cuts its tail, which is the question itself.
        prompt_tokens = self.estimate_tokens(full_prompt)
        if prompt_tokens > self.prompt_budget and context and context_budget > 0:
            overshoot = prompt_tokens - self.prompt_budget
            context_budget = max(0, context_budget - overshoot - _PROMPT_FORMAT_OVERHEAD)
            full_prompt = self._assemble_prompt(system_prompt, user_query, context, context_budget)
            prompt_tokens = self.estimate_tokens(full_prompt)
        if prompt_tokens <= self.prompt_budget:
            return full_prompt
        if self.prompt_budget <= 0:
            return ""

        # Drop residual context before shortening either part of the prompt.
        question = self._assemble_prompt("", user_query, None, 0)
        if self.fits_in_context(question, self.prompt_budget):
            return self._fit_rendered(
                system_prompt, self.prompt_budget, suffix=question
            ) or question
        return self._fit_rendered(
            user_query, self.prompt_budget, middle=True
        )

    def _assemble_prompt(
        self, system_prompt: str, user_query: str, context: str | None, context_budget: int
    ) -> str:
        """Join system prompt, context truncated to ``context_budget`` and question."""
        prompt_parts = [system_prompt]
        if context and context_budget > 0:
            prompt_parts.append(f"\n\n**Context:**\n{self.truncate(context, context_budget)}")
        prompt_parts.append(f"\n\n**Question:** {user_query}")
        return "\n".join(prompt_parts)

    def build_prioritized_context(
        self,
        sections: list[dict[str, Any]],
        total_budget: int,
    ) -> str:
        """Build context from prioritized sections within a token budget.

        Each section is a dict with:
          - ``label``:    str  – heading (e.g. "Recent Q&A")
          - ``content``:  str  – the text
          - ``priority``: int  – lower = higher priority (1 = highest)

        Sections are included in priority order.  When budget runs out,
        remaining sections are truncated or dropped entirely.

        Args:
            sections: List of section dicts
            total_budget: Total tokens available for all context

        Returns:
            Combined context string
        """
        if not sections or total_budget <= 0:
            return ""

        sorted_sections = sorted(sections, key=lambda s: s.get("priority", _DEFAULT_SECTION_PRIORITY))

        result = ""
        for section in sorted_sections:
            content = section["content"]
            if not content.strip():
                continue
            prefix = result + ("\n\n" if result else "")
            heading = f"{prefix}--- {section['label']}"
            candidate = f"{heading} ---\n{content}"
            if self.estimate_tokens(candidate) <= total_budget:
                result = candidate
                continue
            header = f"{heading} (truncated) ---\n"
            if self.estimate_tokens(header) >= total_budget:
                continue
            clipped = self._fit_rendered(
                content, total_budget, prefix=header
            )
            if clipped:
                return clipped
        return result
