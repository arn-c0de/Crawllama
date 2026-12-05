"""Terminal escape injection: web content must not reach the CLI with ESC/CSI/OSC."""
import io

import pytest
from rich.console import Console
from rich.markdown import Markdown

from tools.page_reader import filter_prompt_injection, sanitize_crawled_content_for_llm
from utils.patterns import strip_control_chars
from utils.text_cleaner import get_text_cleaner

OSC52 = "\x1b]52;c;ZWNobyBwd25lZA==\x07"   # write clipboard
HIDDEN = "\x1b[8mhidden\x1b[0m"            # SGR 8 conceal
TITLE = "\x1b]0;Fake title\x07"            # retitle window
C1 = "\x9b31m\x9d0;x\x9c"                  # 8-bit CSI / OSC


@pytest.mark.parametrize("payload", [OSC52, HIDDEN, TITLE, C1, "%1b]52;c;eA==%07"])
def test_filter_strips_terminal_controls(payload):
    out = filter_prompt_injection(f"before {payload} after")
    assert not any(c in out for c in "\x1b\x07\x9b\x9c\x9d")


def test_crawled_page_reaches_rich_without_escapes():
    html = f"<html><body><p>Harmless text {OSC52} {HIDDEN} {TITLE} long enough.</p></body></html>"
    text = sanitize_crawled_content_for_llm(get_text_cleaner().clean_html(html))
    buffer = io.StringIO()
    Console(file=buffer, force_terminal=True, color_system="truecolor").print(Markdown(text))
    out = buffer.getvalue()
    assert "\x1b]52" not in out and "\x1b]0;" not in out and "\x1b[8m" not in out


def test_strip_keeps_whitespace_and_unicode():
    assert strip_control_chars("a\tb\nc\r\nä€😀") == "a\tb\nc\r\nä€😀"
