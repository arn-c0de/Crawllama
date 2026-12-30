"""Cross-client configuration updates under contention and malformed host data."""
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from threading import Barrier

import pytest
from fastapi import HTTPException
from filelock import Timeout

from api.models import ConfigUpdateRequest
from api.routers import config as router
from cli import bootstrap
from cli import config as cli_config
from cli.errors import CrawllamaException
from core.plugins.config import load_plugin_config
from utils import config_file
from utils.config_file import locked_config, read_config, same_setting


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "config.json"
    initial = {"llm": {"model": "stored", "temperature": 0.1, "max_tokens": 400}, "cache": {"enabled": True}}
    path.write_text(json.dumps(initial))
    monkeypatch.setattr(router, "config", deepcopy(initial))
    monkeypatch.setattr(router.app_config, "CONFIG_LOADED_FROM_FILE", True)
    monkeypatch.setattr(cli_config, "_session", cli_config.SessionConfig())
    bootstrap.set_session_config(str(path))
    return path


def patch(category, key, value):
    router._update_and_write_config(ConfigUpdateRequest(category=category, key=key, value=value))


@pytest.mark.parametrize("raw", [
    b"null", b"[]", b'{"llm":false}', b'{"cache":[]}', b'{"a":1,"a":2}',
    b'{"a":[{"b":1,"b":2}]}', b'{"a":NaN}', b'{"a":Infinity}', b'{"a":-Infinity}',
    b'{"a":1e999}', b'{"model":"\xff"}', b'{"a":' + b"[" * 4000,
])
def test_bad_files_are_never_rewritten_by_interactive_edits(settings, raw):
    settings.write_bytes(raw)
    with pytest.raises(CrawllamaException):
        bootstrap.load_config(str(settings))
    assert not bootstrap.save_config({"llm": {"temperature": 0.8}}, str(settings), previous=router.config)
    with pytest.raises(HTTPException) as error:
        patch("llm", "temperature", 0.8)
    assert error.value.status_code == 409
    assert settings.read_bytes() == raw
    assert router.config["llm"]["temperature"] == 0.1


def test_bom_and_unicode_are_supported_across_readers(settings):
    data = {"plugins": {"test": {"enabled": True}}, "llm": {"model": "ä🌊"}}
    settings.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8-sig")
    assert bootstrap.load_config(str(settings)) == data
    assert load_plugin_config(settings) == data["plugins"]


def test_ambiguous_plugin_section_is_not_loaded(settings):
    settings.write_text('{"plugins":{"demo":{"enabled":false,"enabled":true}}}')
    assert load_plugin_config(settings) == {}


@pytest.mark.parametrize(("a", "b"), [(True, 1), (False, 0), ({"a": [1]}, {"a": [True]}), (1, 1.0)])
def test_comparison_preserves_json_types(a, b):
    assert not same_setting(a, b)


def test_api_refuses_same_type_stale_value_and_supports_retry(settings):
    host = read_config(settings)
    host["llm"]["model"] = "host"
    settings.write_text(json.dumps(host))
    with pytest.raises(HTTPException) as error:
        patch("llm", "model", "other")
    assert error.value.status_code == 409
    assert router.config["llm"]["model"] == "stored"
    assert read_config(settings) == host
    patch("llm", "model", "host")
    assert router.config == host


def test_cli_refuses_conflicting_edit_as_one_transaction(settings):
    previous = read_config(settings)
    patch("llm", "temperature", 0.6)
    before = settings.read_bytes()
    changes = {"cache": {"enabled": False}, "llm": {"temperature": 0.9}}
    assert not bootstrap.save_config(changes, str(settings), previous=previous)
    assert settings.read_bytes() == before


@pytest.mark.parametrize("client", ["cli", "api"])
def test_external_replacement_while_serializing_aborts_save(settings, monkeypatch, client):
    host = '{"llm":{"model":"externally saved"}}'
    dump = json.dump

    def replace(*args, **kwargs):
        dump(*args, **kwargs)
        other = settings.with_suffix(".host")
        other.write_text(host)
        other.replace(settings)

    monkeypatch.setattr(config_file.json, "dump", replace)
    if client == "api":
        with pytest.raises(HTTPException) as error:
            patch("llm", "temperature", 0.8)
        assert error.value.status_code == 409
    else:
        assert not bootstrap.save_config({"llm": {"temperature": 0.8}}, str(settings), previous=router.config)
    assert settings.read_text() == host
    assert not list(settings.parent.glob("*.tmp"))
    assert router.config["llm"]["temperature"] == 0.1


def test_two_writers_merge_distinct_fields(settings):
    start = Barrier(2, timeout=5)
    previous = read_config(settings)

    def cli_write():
        start.wait()
        return bootstrap.save_config({"llm": {"temperature": 0.9}}, str(settings), previous=previous)

    def api_write():
        start.wait()
        patch("llm", "max_tokens", 900)

    with ThreadPoolExecutor(max_workers=2) as pool:
        cli = pool.submit(cli_write)
        api = pool.submit(api_write)
        assert cli.result()
        api.result()
    assert read_config(settings)["llm"] == {"model": "stored", "temperature": 0.9, "max_tokens": 900}


def test_file_lock_excludes_writer_in_another_process(settings):
    script = """
import sys
from filelock import FileLock, Timeout
try:
    with FileLock(sys.argv[1] + '.lock', timeout=0):
        print('acquired')
except Timeout:
    print('busy')
"""

    def probe():
        result = subprocess.run(
            [sys.executable, "-c", script, str(settings)], check=True,
            text=True, capture_output=True, timeout=10,
        )
        return result.stdout.strip()

    with locked_config("config.json"):
        assert probe() == "busy"
    assert probe() == "acquired"


def test_api_lock_timeout_is_a_conflict(settings, monkeypatch):
    before = settings.read_bytes()

    def busy(self):
        raise Timeout("busy")

    monkeypatch.setattr(config_file.FileLock, "acquire", busy)
    with pytest.raises(HTTPException) as error:
        patch("llm", "temperature", 0.4)
    assert error.value.status_code == 409
    assert settings.read_bytes() == before


@pytest.mark.parametrize(("category", "key", "good", "bad"), [
    ("llm", "max_tokens", 100, 1.5), ("llm", "max_tokens", 100, True),
    ("llm", "context_window", 0, 1), ("llm", "max_requests_per_minute", 0, -1),
    ("llm", "timeout", 120, 0), ("llm", "model", "stored", "  "),
    ("search", "provider", "duckduckgo", "unknown"),
    ("search", "fallback_providers", ["brave"], ["unknown"]),
    ("search", "fallback_providers", ["serper"], "brave"),
    ("search", "max_results", 10, 0), ("cache", "max_size_mb", 5, -0.5),
    ("rag", "top_k", 10, 21), ("memory", "max_entries", 5, 0),
])
def test_invalid_edits_are_rejected_consistently(settings, category, key, good, bad):
    router.config.setdefault(category, {})[key] = good
    settings.write_text(json.dumps(router.config))
    before = settings.read_bytes()
    with pytest.raises(HTTPException) as error:
        patch(category, key, bad)
    assert error.value.status_code == 400
    assert not bootstrap.save_config({category: {key: bad}}, str(settings), previous=router.config)
    assert settings.read_bytes() == before


def test_api_publishes_an_independent_snapshot(settings):
    router.config["custom"] = {"options": {"labels": ["a"]}}
    settings.write_text(json.dumps(router.config))
    value = {"labels": ["b"]}
    patch("custom", "options", value)
    value["labels"].append("c")
    assert read_config(settings) == router.config


def test_save_through_symlink_preserves_link(settings):
    link = Path("alias.json")
    link.symlink_to(settings)
    assert bootstrap.save_config({"cache": {"enabled": False}}, str(link), previous=router.config)
    assert link.is_symlink()
    assert not read_config(settings)["cache"]["enabled"]


@pytest.mark.parametrize("concurrent", [None, 3, 4])
def test_cli_detects_concurrent_additions_including_null(settings, concurrent):
    previous = read_config(settings)
    host = deepcopy(previous)
    host["llm"]["timeout"] = concurrent
    settings.write_text(json.dumps(host))
    accepted = bootstrap.save_config({"llm": {"timeout": 4}}, str(settings), previous=previous)
    assert accepted is (concurrent == 4)
    assert read_config(settings) == host


def test_recreating_removed_setting_is_cli_only(settings):
    previous = read_config(settings)
    host = deepcopy(previous)
    del host["llm"]["temperature"]
    settings.write_text(json.dumps(host))
    with pytest.raises(HTTPException) as error:
        patch("llm", "temperature", 0.9)
    assert error.value.status_code == 409
    assert read_config(settings) == host
    assert bootstrap.save_config({"llm": {"temperature": 0.9}}, str(settings), previous=previous)
    assert read_config(settings)["llm"]["temperature"] == 0.9
