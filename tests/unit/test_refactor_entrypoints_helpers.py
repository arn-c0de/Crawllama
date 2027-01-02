"""Helpers introduced while deduplicating the CLI, API and arena entry points."""
import pytest

from api import dependencies
from arena.statistics import mean
from cli import bootstrap, providers, settings_editor, ui


def test_provider_registry_matches_supported_providers():
    assert providers.PROVIDER_NAMES == ["ollama", "openai", "anthropic", "groq"]
    assert not providers.needs_api_key("ollama")
    assert providers.needs_api_key("openai")
    assert not providers.needs_api_key("unknown")
    assert providers.PROVIDERS["groq"].api_key_env == "GROQ_API_KEY"
    assert providers.api_key_env_var("anthropic") == "ANTHROPIC_API_KEY"


def test_ollama_base_url_strips_trailing_slash_and_defaults():
    assert providers.ollama_base_url({"base_url": "http://h:11434/"}) == "http://h:11434"
    assert providers.ollama_base_url({}) == providers.DEFAULT_OLLAMA_BASE_URL


def test_suggest_default_model_for_cloud_providers(monkeypatch):
    monkeypatch.setattr(bootstrap, "fetch_local_ollama_models", lambda config: ([], "down"))
    assert bootstrap._suggest_default_model("openai", {}) == "gpt-4o-mini"
    assert bootstrap._suggest_default_model("anthropic", {}) == "claude-opus-4-8"
    assert bootstrap._suggest_default_model("groq", {}) == "llama-3.3-70b-versatile"
    assert bootstrap._suggest_default_model("ollama", {}) == "qwen3:8b"


@pytest.mark.parametrize(
    ("config", "expected_tokens", "expected_context"),
    [
        ({"llm": {"provider": "ollama", "max_tokens": 2048}}, 16000, 16000),
        ({"llm": {"provider": "ollama", "max_tokens": 8000}}, 8000, None),
        ({"llm": {"provider": "openai", "max_tokens": 16000}}, 2048, 6000),
        ({"llm": {"provider": "openai", "max_tokens": 4096}}, 4096, None),
        ({"llm": {"provider": "groq"}}, 2048, 6000),
    ],
)
def test_adjust_config_for_provider(config, expected_tokens, expected_context):
    adjusted = bootstrap.adjust_config_for_provider(config)
    assert adjusted["llm"]["max_tokens"] == expected_tokens
    assert adjusted.get("security", {}).get("max_context_length") == expected_context
    assert ("context_limits" in adjusted) == (expected_context is not None)


def test_adjusted_context_limits_are_not_shared_between_configs():
    first = bootstrap.adjust_config_for_provider({"llm": {"provider": "openai"}})
    first["context_limits"]["small"] = 1
    second = bootstrap.adjust_config_for_provider({"llm": {"provider": "openai"}})
    assert second["context_limits"]["small"] == 1500


def test_clear_configured_cache_uses_config_cache_dir(tmp_path):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    bootstrap.clear_configured_cache({"paths": {"cache_dir": str(cache_dir)}})


@pytest.mark.parametrize(("answer", "expected"), [("y", True), ("n", False)])
def test_confirm(monkeypatch, answer, expected):
    seen = {}

    def ask(prompt, **kwargs):
        seen.update(kwargs, prompt=prompt)
        return answer

    monkeypatch.setattr(ui.Prompt, "ask", ask)
    assert ui.confirm("[cyan]Go?[/cyan]", default=False) is expected
    assert seen == {"prompt": "[cyan]Go?[/cyan]", "choices": ["y", "n"], "default": "n"}


def test_ask_toggle_only_writes_on_change(monkeypatch):
    monkeypatch.setattr(ui.Prompt, "ask", lambda *a, **k: "n")
    toggle = settings_editor.Setting("enabled", "Thing", prompt="Enable?", default=True)
    section = {"enabled": True}
    settings_editor._edit_toggle(section, toggle)
    assert section == {"enabled": False}

    untouched = {}
    monkeypatch.setattr(ui.Prompt, "ask", lambda *a, **k: "y")
    settings_editor._edit_toggle(untouched, toggle)
    assert untouched == {}


def test_show_settings_renders_every_overview_row(monkeypatch):
    printed = []
    monkeypatch.setattr(settings_editor.console, "print", printed.append)
    settings_editor.show_settings({"llm": {"model": "m"}, "rag": {"embedding_model": "ignored"}})
    table = printed[1]
    labels = list(table.columns[1].cells)
    values = list(table.columns[2].cells)
    assert len(labels) == sum(len(category.settings) for category in settings_editor.SETTINGS)
    assert values[0] == "ollama" and values[1] == "m"
    assert values[labels.index("Embedding Model")] == "Local ONNX (all-MiniLM-L6-v2)"
    assert values[labels.index("TTL Hours")] == "N/A"


def test_prune_idle_keys_at_the_tracking_limit():
    now = 1000.0
    small = {"idle": [now - 120], "empty": []}
    dependencies._prune_idle_keys(small, now)
    assert set(small) == {"idle", "empty"}

    counts = {f"k{i}": [now - 120] for i in range(dependencies._MAX_TRACKED_KEYS)}
    counts["active"] = [now - 1]
    counts["empty"] = []
    dependencies._prune_idle_keys(counts, now)
    assert set(counts) == {"active"}


def test_mean():
    assert mean([]) is None
    assert mean([1.0, 2.0, 6.0]) == 3.0
    assert mean(x for x in (2, 4)) == 3.0
