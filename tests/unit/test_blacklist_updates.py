"""Transactional domain rule updates and persistence."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from utils.domain_blacklist import DomainBlacklist


@pytest.mark.parametrize("data", [None, b"new\n\xff", b"new\n[invalid", b"(.+)+", b"a{99999999999999999}"])
def test_failed_reload_retains_active_rules(tmp_path, data):
    path = tmp_path / "rules"
    path.write_text("previous")
    rules = DomainBlacklist(categories=[], blacklist_file=str(path))
    if data is None:
        path.unlink()
    else:
        path.write_bytes(data)
    assert rules.reload() is False
    assert rules.patterns == {"previous"}
    assert rules.is_blacklisted("previous.example")


def test_no_file_reload_preserves_manual_patterns():
    rules = DomainBlacklist(categories=[], custom_blacklist=["manual"])
    assert rules.reload() is False
    assert rules.patterns == {"manual"}


def test_additive_load_failure_does_not_publish_partial_file(tmp_path):
    path = tmp_path / "rules"
    path.write_bytes(b"partial\n" * 2000 + b"\xff")
    rules = DomainBlacklist(categories=[], custom_blacklist=["original"])
    assert not rules.load_from_file(str(path))
    assert rules.patterns == {"original"}


def test_replacement_retains_enabled_defaults_and_handles_bom(tmp_path):
    path = tmp_path / "rules"
    path.write_text("# comment\n\n  new  \nnew\n", encoding="utf-8-sig")
    rules = DomainBlacklist(categories=["spam"], custom_blacklist=["old"])
    assert rules.reload_from_file(str(path))
    assert rules.patterns == set(rules.DEFAULT_BLACKLIST["spam"]) | {"new"}
    assert rules.is_blacklisted("new.example")
    assert not rules.is_blacklisted("old.example")


def test_save_failure_preserves_existing_file(tmp_path, monkeypatch):
    path = tmp_path / "rules"
    path.write_text("previous")
    rules = DomainBlacklist(categories=[], custom_blacklist=["new"])
    monkeypatch.setattr("utils.private_files.os.replace", Mock(side_effect=OSError))
    assert rules.save_to_file(str(path)) is False
    assert path.read_text() == "previous"
    assert list(tmp_path.iterdir()) == [path]


def test_batch_uses_consistent_snapshot(monkeypatch):
    rules = DomainBlacklist(categories=[], custom_blacklist=["old"])
    matches = rules._matches

    def replace_during_lookup(url, patterns):
        rules.update_from_list(["new"], replace=True)
        return matches(url, patterns)

    monkeypatch.setattr(rules, "_matches", replace_during_lookup)
    urls = ["old.example", "new.example"]
    assert rules.filter_urls(urls) == ["new.example"]
    assert rules.filter_urls(urls) == ["old.example"]


def test_parallel_additions_are_preserved():
    rules = DomainBlacklist(categories=[])
    patterns = [f"site{i}" for i in range(45)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(rules.add_pattern, patterns))
    assert rules.patterns == set(patterns)
    assert len(rules.compiled_patterns) == len(patterns)


def test_logs_do_not_contain_urls_or_custom_patterns(caplog):
    rules = DomainBlacklist(categories=[], custom_blacklist=["hidden-site", "[hidden-pattern"])
    assert not rules.filter_urls(["https://hidden-site.example/secret-query"])
    assert "secret-query" not in caplog.text
    assert "hidden-pattern" not in caplog.text
