"""The settings schema drives both the overview and the prompts of the editor."""
import pytest

from cli import settings_editor
from cli.settings_editor import _CATEGORIES, SETTINGS, _edit_category

EDITABLE = [
    pytest.param(category, setting, id=f"{category.section}.{setting.key}")
    for category in SETTINGS
    for setting in category.settings
    if setting.edit
]


def answer_with(monkeypatch, answers=None):
    """Answer the prompts named in *answers* (by prompt text) and accept the default elsewhere.

    The y/n prompts of cli.ui use the same Prompt class.
    """
    answers = answers or {}

    def ask(prompt, **kwargs):
        return next((value for text, value in answers.items() if text in prompt), kwargs["default"])

    monkeypatch.setattr(settings_editor.Prompt, "ask", ask)
    monkeypatch.setattr(settings_editor, "_print_settings_model_suggestions", lambda *args: None)


def test_category_menu_keeps_its_names_and_order():
    assert list(_CATEGORIES) == ["llm", "search", "rag", "cache", "osint", "memory", "hallucination", "ui"]
    keys = [(category.section, setting.key) for category in SETTINGS for setting in category.settings]
    assert len(keys) == len(set(keys))


@pytest.mark.parametrize(("category", "setting"), EDITABLE)
def test_editable_setting_is_consistent(category, setting):
    assert setting.prompt and setting.default is not None and not setting.custom
    if setting.choices:
        assert setting.default in setting.choices
    if setting.edit in (settings_editor._edit_number, settings_editor._edit_limit):
        assert type(setting.default) in (int, float)
        assert setting.low is None or setting.low <= setting.default
        assert setting.high is None or setting.default <= setting.high
        if setting.low is not None and setting.high is not None:
            assert f"{setting.low}-{setting.high})" in setting.prompt
    elif setting.edit is settings_editor._edit_toggle:
        assert isinstance(setting.default, bool)
    else:
        assert isinstance(setting.default, bool) != bool(setting.choices)


def test_numeric_setting_writes_its_key(monkeypatch):
    answer_with(monkeypatch, {"Max Search Results": "7"})
    config = {"search": {"provider": "ddg", "max_results": 10}}
    _edit_category(config, _CATEGORIES["search"])
    assert config == {"search": {"provider": "ddg", "max_results": 7}}


def test_out_of_range_number_keeps_the_stored_value(monkeypatch):
    answer_with(monkeypatch, {"Max Search Results": "101", "Temperature": "1.5"})
    config = {"search": {"max_results": 10}, "llm": {"provider": "ollama", "model": "m", "temperature": 0.2}}
    _edit_category(config, _CATEGORIES["search"])
    _edit_category(config, _CATEGORIES["llm"])
    assert config == {"search": {"max_results": 10}, "llm": {"provider": "ollama", "model": "m", "temperature": 0.2}}


def test_choice_setting_writes_its_key(monkeypatch):
    answer_with(monkeypatch, {"Safesearch Mode": "off"})
    config = {"osint": {"max_results": 5}}
    _edit_category(config, _CATEGORIES["osint"])
    assert config == {"osint": {"max_results": 5, "safesearch": "off"}}


def test_true_false_setting_stores_a_bool(monkeypatch):
    answer_with(monkeypatch, {"Auto Clear on Clear": "true"})
    config = {"memory": {"enabled": True}}
    _edit_category(config, _CATEGORIES["memory"])
    assert config == {"memory": {"enabled": True, "auto_clear_on_clear": True}}


def test_accepting_every_default_writes_only_seeded_and_silent_sections(monkeypatch):
    answer_with(monkeypatch)
    config = settings_editor.edit_settings({})
    assert config == {
        "rag": {"enabled": True, "embedding_model": "nomic-embed-text", "top_k": settings_editor.DEFAULT_TOP_K},
        "osint": {"max_results": 20, "email_search_limit": 50, "phone_search_limit": 50, "general_osint_limit": 100},
        "memory": {
            "enabled": True,
            "auto_clear_on_clear": False,
            "max_entries": 1000,
            "max_file_size_mb": 10,
            "file_path": "data/memory.json",
        },
        "hallucination_detection": {
            "enabled": False,
            "warning_mode": "flag_response",
            "hallucination_threshold": 0.7,
            "context_alignment_threshold": 0.4,
            "fact_checking_enabled": True,
        },
        "ui": {"show_adaptive_report": True},
    }


def test_note_follows_only_a_change(monkeypatch):
    printed = []
    monkeypatch.setattr(settings_editor.console, "print", lambda *args: printed.append(args[0] if args else ""))
    answer_with(monkeypatch)
    config = {"llm": {"provider": "ollama", "model": "m"}}
    _edit_category(config, _CATEGORIES["llm"])
    assert not any("Recommendation" in line for line in printed)
    answer_with(monkeypatch, {"Max Tokens": "8000"})
    _edit_category(config, _CATEGORIES["llm"])
    assert config["llm"]["max_tokens"] == 8000
    assert any("Recommendation" in line for line in printed)
