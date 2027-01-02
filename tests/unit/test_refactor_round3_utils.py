"""Helpers introduced by the third refactoring round in utils/ and tools/."""
import os
import stat

import pytest

from tools import page_reader, search_ranking, web_search
from utils import content_sanitizer
from utils.async_utils import _search_result
from utils.parallel_search import ParallelSearchManager
from utils.private_files import chmod_quietly, create_owner_only
from utils.secure_config import _API_KEY_INFO, MANAGED_API_KEYS
from utils.validators import _get_dns_executor


def test_page_reader_reexports_the_shared_sanitizers():
    for name in ("sanitize_for_output", "filter_prompt_injection", "sanitize_crawled_content_for_llm"):
        assert getattr(page_reader, name) is getattr(content_sanitizer, name)
    assert web_search.filter_prompt_injection is content_sanitizer.filter_prompt_injection


def test_external_content_markers_wrap_sanitized_text():
    wrapped = content_sanitizer.sanitize_crawled_content_for_llm("hello")
    assert wrapped == "[EXTERNAL_WEB_CONTENT_START]\nhello\n[EXTERNAL_WEB_CONTENT_END]"
    assert content_sanitizer.filter_prompt_injection("please jailbreak now") == "please [FILTERED_CONTENT] now"


def test_link_list_block_caps_and_reports_the_remainder():
    links = [f"https://example.com/{n}" for n in range(4)]
    assert page_reader._link_list_block("Contact Subpages", links, 2) == (
        "\n--- Contact Subpages (4) ---\n- https://example.com/0\n- https://example.com/1"
    )
    assert page_reader._link_list_block("Additional Subpages", links, 2, show_remaining=True).endswith(
        "- https://example.com/1\n... and 2 more"
    )


def test_is_html_reads_the_content_type():
    class Response:
        def __init__(self, content_type):
            self.headers = {"Content-Type": content_type} if content_type else {}

    assert page_reader._is_html(Response("text/html; charset=utf-8"))
    assert not page_reader._is_html(Response("application/pdf"))
    assert not page_reader._is_html(Response(None))


def test_search_defaults_are_shared_constants():
    assert search_ranking.DEFAULT_REGION == "de-de"
    assert search_ranking.DEFAULT_RANKING_PROFILE == "balanced"
    assert search_ranking.resolve_ranking_profile("plain question", requested_profile="") == "balanced"
    assert web_search.search_with_fallback.__defaults__ is not None


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_owner_only_file_helpers(tmp_path):
    target = tmp_path / "app.log"
    create_owner_only(target)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    target.write_text("kept")
    create_owner_only(target)
    assert target.read_text() == "kept"

    target.chmod(0o644)
    chmod_quietly(target)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    chmod_quietly(tmp_path / "missing")  # never raises


def test_managed_keys_follow_the_key_table():
    assert MANAGED_API_KEYS == tuple(_API_KEY_INFO) == ("SERPER_API_KEY", "BRAVE_API_KEY", "OPENAI_API_KEY")
    assert all({"description", "url", "optional"} <= set(info) for info in _API_KEY_INFO.values())


def test_dns_executor_is_one_shared_pool():
    assert _get_dns_executor() is _get_dns_executor()


def test_search_result_always_has_all_keys():
    assert _search_result("ddg", "q", result="r") == {"source": "ddg", "query": "q", "result": "r", "error": None}
    assert _search_result("ddg", "q", error="boom") == {"source": "ddg", "query": "q", "result": None, "error": "boom"}


def test_multi_aspect_search_keeps_its_result_keys():
    manager = ParallelSearchManager(max_workers=2)
    result = manager.multi_aspect_search("python", lambda q: f"hit {q}", {"a": "{query} a"})
    assert list(result) == ["combined_result", "aspect_results", "errors"]
    assert result["aspect_results"] == {"a": "hit python a"}

    timed = manager.parallel_search("python", ["a"], lambda q: f"hit {q}")
    assert list(timed) == [
        "combined_result", "aspect_results", "errors", "elapsed_time", "aspects_completed", "total_aspects",
    ]
    assert timed["aspects_completed"] == 1 and timed["total_aspects"] == 1


def test_sanitize_for_output_blocks_every_scheme_in_one_pass():
    text = "JavaScript:alert(1) data:x VBSCRIPT:y ms-its:z jar:file:about:res:mhtml: metadata: a<b"
    assert content_sanitizer.sanitize_for_output(text) == (
        "blocked:alert(1) blocked:x blocked:y blocked:z blocked:blocked:blocked:blocked:blocked: metablocked: a&lt;b"
    )
    # The replacement never forms a new scheme, so a second pass changes nothing.
    once = content_sanitizer.sanitize_for_output("javajavascript:script:")
    assert once == "javablocked:script:"
    assert content_sanitizer._DANGEROUS_PROTOCOL_RE.sub("blocked:", once) == once
