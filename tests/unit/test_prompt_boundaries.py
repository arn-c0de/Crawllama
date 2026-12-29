"""Regression cases for model-specific token counts and conversation trimming."""
from copy import deepcopy

import pytest

from core.context_manager import ContextManager
from core.prompt_budget import fit_messages_to_budget
from utils.text_cleaner import TextCleaner, get_text_cleaner


class ByteEncoding:
    """Deterministic tokenizer whose boundaries may split a Unicode character."""

    encode = staticmethod(str.encode)

    @staticmethod
    def decode(tokens):
        return tokens.decode(errors="replace")


@pytest.fixture
def manager():
    cm = ContextManager(model_context_window=80, response_tokens=20)
    cm.text_cleaner = TextCleaner.__new__(TextCleaner)
    cm.text_cleaner.encoding = ByteEncoding()
    return cm


def test_model_change_selects_its_own_tokenizer():
    first = get_text_cleaner("gpt-4o-mini")
    second = get_text_cleaner("gpt-3.5-turbo")
    assert first is get_text_cleaner("gpt-4o-mini")
    assert first is not second
    assert second.model_name == "gpt-3.5-turbo"


@pytest.mark.parametrize("limit", [-3, 0, 1, 3, 4, 5, 6, 8, 15])
def test_truncation_includes_marker_and_preserves_unicode(manager, limit):
    text = "a🌊ä" * 10
    result = manager.truncate(text, limit)
    assert manager.estimate_tokens(result) <= max(limit, 0)
    assert text.startswith(result.removesuffix("..."))
    assert "�" not in result


def test_approximation_reserves_custom_marker(manager):
    manager.text_cleaner.encoding = None
    assert manager.text_cleaner.truncate_by_tokens("abcdefghijk", 2, "..") == "abcdef.."


def test_overflow_preserves_question_before_system_and_context(manager):
    prompt = manager.build_prompt("rules " * 100, "Why?", "irrelevant" * 100)
    assert prompt.startswith("rules")
    assert prompt.endswith("**Question:** Why?")
    assert manager.estimate_tokens(prompt) <= manager.prompt_budget


def test_oversize_question_keeps_both_ends(manager):
    prompt = manager.build_prompt("system", "start" + "🌊" * 80 + "end?")
    assert prompt.startswith("start") and prompt.endswith("end?")
    assert manager.estimate_tokens(prompt) <= manager.prompt_budget


def test_sections_count_headers_and_separators(manager):
    sections = [
        {"label": "x" * 80, "content": "skipped"},
        {"label": "A", "content": "first"},
        {"label": "B", "content": "ä" * 100},
    ]
    text = manager.build_prioritized_context(sections, 50)
    assert text.startswith("--- A ---\nfirst\n\n--- B (truncated) ---\nä")
    assert manager.estimate_tokens(text) <= 50


@pytest.mark.parametrize(("size", "overlap"), [(0, 0), (-1, 0), (3, -1)])
def test_bad_chunk_options(manager, size, overlap):
    with pytest.raises(ValueError):
        manager.split_into_chunks("some text", size, overlap)


def test_chunk_overlap_stops_at_last_character(manager):
    assert manager.split_into_chunks("abcdefghi", 6, 99) == ["abcdef", "defghi"]
    chunks = manager.split_into_chunks("ä" * 21, 6, 0)
    assert chunks == ["äää"] * 7


def test_evict_complete_turn_keep_instructions_and_recent_history():
    messages = [
        {"role": "system", "content": "rules"},
        {"role": "user", "content": "old"},
        {"role": "assistant", "content": None, "tool_calls": [{}]},
        {"role": "tool", "content": "x" * 100},
        {"role": "developer", "content": "extra"},
        {"role": "user", "content": "recent"},
        {"role": "assistant", "content": "reply"},
        {"role": "user", "content": "question"},
    ]
    original = deepcopy(messages)
    assert fit_messages_to_budget(messages, 18, 10) == [messages[0], *messages[4:]]
    assert messages == original


@pytest.mark.parametrize("window", [10, 11, 12])
def test_impossible_reserve_never_silently_drops_instructions(window):
    with pytest.raises(ValueError):
        fit_messages_to_budget([{"role": "user", "content": "question"}], window, 10, "abcdefgh")


@pytest.mark.parametrize("window", [2, 32, 64, 128, 256])
def test_automatic_reservation_keeps_space_for_input(window):
    cm = ContextManager(model_context_window=window)
    assert 0 < cm.prompt_budget < window
