"""Regression tests for configuration response redaction."""

import pytest

from api.validation import filter_sensitive_config


def test_sensitive_config_values_are_redacted_in_response_shape():
    filtered = filter_sensitive_config(
        {
            "api_key": "super-secret",
            "nested": {"access_token": "token-value"},
            "endpoint": "https://user:password@example.com/api",
        }
    )

    assert filtered["api_key"] == "***REDACTED***"
    assert filtered["nested"]["access_token"] == "***REDACTED***"
    assert filtered["endpoint"] == "https://***@example.com/api"


def test_header_credentials_and_camel_case_names_are_redacted():
    assert filter_sensitive_config({
        "headers": {"Authorization": "Bearer example"},
        "clientSecret": "example",
        "refreshToken": "example",
        "maxTokens": 256,
    }) == {
        "headers": {"Authorization": "***REDACTED***"},
        "clientSecret": "***REDACTED***",
        "refreshToken": "***REDACTED***",
        "maxTokens": 256,
    }


def test_patch_inherits_category_redaction_and_writes_private_config(tmp_path, monkeypatch):
    import asyncio
    import json
    import os
    import stat

    from api.models import ConfigUpdateRequest
    from api.routers import config as router

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(router, "config", {"credentials": {"service": "initial"}})
    monkeypatch.setattr(router.app_config, "CONFIG_LOADED_FROM_FILE", True)
    (tmp_path / "config.json").write_text('{"credentials": {"service": "initial"}}')
    old_temp = tmp_path / "config.json.tmp"
    old_temp.write_text("existing")
    result = asyncio.run(router.update_config(ConfigUpdateRequest(
        category="credentials", key="service", value="replacement",
    )))

    assert result["value"] == "***REDACTED***"
    assert "replacement" not in json.dumps(result)
    assert old_temp.read_text() == "existing"
    config_path = tmp_path / "config.json"
    assert json.loads(config_path.read_text()) == {"credentials": {"service": "replacement"}}
    if os.name == "posix":
        assert stat.S_IMODE(config_path.stat().st_mode) == 0o600


def test_config_update_keeps_host_edits_made_after_startup(tmp_path, monkeypatch):
    import asyncio
    import json

    from api.models import ConfigUpdateRequest
    from api.routers import config as router

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(router, "config", {"llm": {"model": "old"}, "plugins": {"demo": {"sha256": "aaa"}}})
    monkeypatch.setattr(router.app_config, "CONFIG_LOADED_FROM_FILE", True)
    path = tmp_path / "config.json"
    # The host approved a new plugin hash after the API started
    path.write_text(json.dumps({"llm": {"model": "old"}, "plugins": {"demo": {"sha256": "bbb"}}}))
    asyncio.run(router.update_config(ConfigUpdateRequest(category="llm", key="model", value="new")))
    assert json.loads(path.read_text()) == {"llm": {"model": "new"}, "plugins": {"demo": {"sha256": "bbb"}}}


def test_config_update_refuses_plugin_settings(tmp_path, monkeypatch):
    import asyncio

    import pytest
    from fastapi import HTTPException

    from api.models import ConfigUpdateRequest
    from api.routers import config as router

    monkeypatch.setattr(router, "config", {"plugins": {"demo": {"enabled": False}}})
    request = ConfigUpdateRequest(category="plugins", key="demo", value={"enabled": True, "sha256": "x"})
    with pytest.raises(HTTPException) as error:
        asyncio.run(router.update_config(request))
    assert error.value.status_code == 403


def test_nonfinite_config_update_preserves_saved_and_live_values(tmp_path, monkeypatch):
    import asyncio

    import pytest
    from fastapi import HTTPException

    from api.models import ConfigUpdateRequest
    from api.routers import config as router

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(router, "config", {"llm": {"options": {"temperature": 0.7}}})
    monkeypatch.setattr(router.app_config, "CONFIG_LOADED_FROM_FILE", True)
    path = tmp_path / "config.json"
    original = '{"llm":{"options":{"temperature":0.7}}}'
    path.write_text(original)
    request = ConfigUpdateRequest(category="llm", key="options", value={"temperature": float("inf")})
    with pytest.raises(HTTPException) as error:
        asyncio.run(router.update_config(request))
    assert error.value.status_code == 400
    assert path.read_text() == original
    assert router.config["llm"]["options"] == {"temperature": 0.7}


def test_config_and_log_urls_hide_credentials_and_keep_ordinary_fields():
    from utils.sanitize import sanitize_exception_message

    raw = ("Proxy socks5://user:p@ss@[::1]:9050/path?"
           "page=a%20b&api%5Fkey=private-value&page=2#private-fragment")
    expected = ("Proxy socks5://***@[::1]:9050/path?"
                "page=a%20b&api%5Fkey=***REDACTED***&page=2#***REDACTED***")
    config = {"providers": [{"address": raw}]}
    assert filter_sensitive_config(config)["providers"][0]["address"] == expected
    assert config["providers"][0]["address"] == raw
    assert sanitize_exception_message(raw) == expected


def test_url_parse_errors_keep_input_out_of_debug_logs(caplog):
    import logging

    from utils.sanitize import sanitize_url_for_logging

    with caplog.at_level(logging.DEBUG, logger="crawllama"):
        result = sanitize_url_for_logging("http://[private-value]/")
    assert "private-value" not in result
    assert "private-value" not in caplog.text


@pytest.mark.parametrize(("read_only", "category", "key", "value"), [
    (True, "llm", "model", "demo"),
    (False, "plugins", "enabled", True),
    (False, "llm", "base_url", "https://provider.example"),
    (False, "tor", "enabled", False),
])
def test_host_managed_settings_require_host_configuration(monkeypatch, read_only, category, key, value):
    import pytest
    from fastapi import HTTPException

    from api.models import ConfigUpdateRequest
    from api.routers.config import _validate_config_update

    if read_only:
        monkeypatch.setenv("CRAWLLAMA_CONFIG_READ_ONLY", "true")
    else:
        monkeypatch.delenv("CRAWLLAMA_CONFIG_READ_ONLY", raising=False)
    update = ConfigUpdateRequest(category=category, key=key, value=value)
    with pytest.raises(HTTPException) as error:
        _validate_config_update(update)
    assert error.value.status_code == 403


@pytest.mark.parametrize("on_disk", [{}, {"llm": {}}, {"llm": {"model": ["new"]}}])
async def test_config_patch_refuses_removed_or_retyped_host_setting(tmp_path, monkeypatch, on_disk):
    import json

    from fastapi import HTTPException

    from api.models import ConfigUpdateRequest
    from api.routers import config as router

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(router, "config", {"llm": {"model": "initial"}})
    monkeypatch.setattr(router.app_config, "CONFIG_LOADED_FROM_FILE", True)
    path = tmp_path / "config.json"
    original = json.dumps(on_disk)
    path.write_text(original)
    with pytest.raises(HTTPException) as error:
        await router.update_config(ConfigUpdateRequest(category="llm", key="model", value="replacement"))
    assert error.value.status_code == 409
    assert path.read_text() == original
    assert router.config["llm"]["model"] == "initial"


@pytest.mark.parametrize("separator", [",", ";"])
def test_redacts_each_endpoint_in_compact_url_list(separator):
    from utils.sanitize import sanitize_exception_message

    raw = separator.join(["https://a.example/path,a", "https://u:pass@b.example/x?token=secret", "redis://u:p@c.example"])
    expected = separator.join(["https://a.example/path,a", "https://***@b.example/x?token=***REDACTED***", "redis://***@c.example"])
    assert filter_sensitive_config({"endpoints": raw}) == {"endpoints": expected}
    assert sanitize_exception_message(raw) == expected


def test_crawled_content_redacts_url_secrets_before_decoding_delimiters():
    from utils.content_sanitizer import sanitize_crawled_content_for_llm

    text = "https://example.org/?sig=fixture%26private-tail#access_token=fragment-fixture"
    cleaned = sanitize_crawled_content_for_llm(text)
    assert "private-tail" not in cleaned
    assert "fragment-fixture" not in cleaned
    assert "https://example.org/?sig=***REDACTED***#access_token=***REDACTED***" in cleaned


def test_ordinary_parameters_that_contain_a_secret_word_keep_their_value():
    from utils.sanitize import sanitize_url_for_reference

    plain = "https://example.com/search?author=king&keyword=python&passage=3&sidebar=1"
    assert sanitize_url_for_reference(plain) == plain
    secret = sanitize_url_for_reference(
        "https://example.com/?api_key=a&apikey=b&authToken=c&auth=d&X-Amz-Signature=e&sid=f&PHPSESSID=g&pwd=h"
    )
    assert secret == (
        "https://example.com/?api_key=***REDACTED***&apikey=***REDACTED***&authToken=***REDACTED***"
        "&auth=***REDACTED***&X-Amz-Signature=***REDACTED***&sid=***REDACTED***&PHPSESSID=***REDACTED***"
        "&pwd=***REDACTED***"
    )
