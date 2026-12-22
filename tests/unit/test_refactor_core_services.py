"""Tests for helpers introduced by the core-services refactoring."""
from unittest.mock import MagicMock, patch

import pytest
import requests

from core.hallu import HallucinationDetector, HallucinationResult
from core.health.rich_dashboard import threshold_color
from core.llm_client import OllamaClient
from core.unified_loader import UnifiedLoader


def _client(**kwargs) -> OllamaClient:
    return OllamaClient(max_requests_per_minute=0, **kwargs)


def test_generate_honours_configured_retry_settings():
    client = _client(max_retries=2, retry_min_wait=0, retry_max_wait=0)
    with patch.object(client, "_ensure_connection", side_effect=requests.ConnectionError("down")) as probe:
        with pytest.raises(requests.ConnectionError):
            client.generate("hi")
    assert probe.call_count == 2


def test_generate_default_retry_policy_unchanged():
    retrying = _client()._retrying()
    assert retrying.stop.max_attempt_number == 3
    assert (retrying.wait.min, retrying.wait.max) == (2, 10)


def test_generate_does_not_retry_other_errors():
    client = _client(retry_min_wait=0, retry_max_wait=0)
    with patch.object(client, "_ensure_connection", side_effect=ValueError("bad")) as probe:
        with pytest.raises(ValueError):
            client.generate("hi")
    assert probe.call_count == 1


def test_enable_hallucination_detection_keeps_caller_config():
    client = _client()
    config = {"detection_level": "low"}
    client.enable_hallucination_detection(config)
    assert config == {"detection_level": "low"}
    assert client.hallu_enabled and client.hallu_detector.enabled


def test_disabled_result_is_shared():
    expected = HallucinationResult.disabled()
    assert expected.risk_level == "disabled" and expected.context_alignment == 1.0
    assert HallucinationDetector({"enabled": False}).detect("text") == expected
    client = _client()
    assert client._check_hallucination("text", "prompt") == expected


@pytest.mark.parametrize("value,color", [(0, "green"), (59.9, "green"), (60, "yellow"), (79.9, "yellow"), (80, "red")])
def test_threshold_color(value, color):
    assert threshold_color(value, 60, 80) == color


def test_resource_cache_evicts_least_recently_used():
    loader = UnifiedLoader()
    loader._max_cached_resources = 2
    loader.get_resource("a", lambda: 1)
    loader.get_resource("b", lambda: 2)
    loader.get_resource("a", MagicMock(side_effect=AssertionError("cached")))
    loader.get_resource("c", lambda: 3)
    assert list(loader._resource_cache) == ["a", "c"]


def test_tool_config_without_class_or_func_is_rejected():
    loader = UnifiedLoader()
    loader._tool_configs["broken"] = {"module": "json"}
    with pytest.raises(ValueError, match="'class' or 'func'"):
        loader.get_tool("broken")
    other = UnifiedLoader()
    assert "broken" not in other._tool_configs
