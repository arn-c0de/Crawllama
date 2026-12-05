"""Fast token estimate without a tokenizer.

Kept dependency-free (no tiktoken import), so the LLM client layer and the
health dashboards can use it cheaply. ``TextCleaner.estimate_tokens`` uses
tiktoken when available and falls back to this estimate.
"""

# Rough average for English/German text with common LLM tokenizers.
CHARS_PER_TOKEN = 4


def rough_token_count(text: str) -> int:
    """Approximate token count of ``text`` (``len // CHARS_PER_TOKEN``)."""
    return len(text) // CHARS_PER_TOKEN
