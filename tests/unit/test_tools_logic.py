"""Regressions in the search, page, document index and OSINT tools."""
import sqlite3
from contextlib import closing
from json import dumps
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
import requests

from core import llm_client
from core.ollama_http import OllamaSession
from tools import page_reader, wiki_lookup
from tools import web_search as web
from tools.documents import UploadPart
from tools.import_breaches import import_file
from tools.ollama_embeddings import OllamaEncoder, configured_encoder
from tools.osint_formatting import _format_intelligence_sections
from tools.osint_tool import OSINTTool
from tools.page_reader import extract_links, find_contact_pages
from tools.rag_search import EmbeddingUnavailable
from tools.search_options import search_options
from tools.search_ranking import rerank_results, resolve_query_settings, resolve_ranking_profile
from tools.vector_index import VectorIndex
from utils import wikimedia
from utils.http_response import response_text
from utils.wikimedia import WikiPage


@pytest.mark.parametrize(("query", "expected"), [
    ("node.js tutorial", []),
    ("python main.py error", []),
    ("mail bob.smith@acme.com", []),
    ("mail bob-smith@my-shop.de", []),
    ("covid-19 e-mail 2026-12-31", []),
    ("müller-bau.de kontakt", []),
    ("news -spiegel.de", []),
    ("see https://example.com/a/file.html", ["example.com"]),
    ("is example.com. down", ["example.com"]),
    ("mercedes-benz preise", ["mercedes-benz.de"]),
])
def test_only_real_domains_get_a_supplemental_search(query, expected):
    assert web._extract_domain_candidates(query, "de-de") == expected


@pytest.mark.parametrize(("query", "found", "expected"), [
    ("aktuelle python-version", "https://www.python.org/", []),
    ("mercedes-benz preise", "https://www.mercedes-benz.com/", ["mercedes-benz.de"]),
    ("news on example.org", "https://other.example/", ["example.org"]),
])
def test_a_guessed_domain_needs_a_matching_result(monkeypatch, query, found, expected):
    searched = []
    rows = [{"title": "t", "url": found, "snippet": ""}]
    monkeypatch.setattr(web, "web_search", lambda *_args, **_kwargs: rows)
    monkeypatch.setattr(web, "_supplement_missing_domains", lambda results, domains, *_args: searched.extend(domains) or results)
    assert web._duckduckgo_search(web._ResolvedQuery(query, "de-de", "general"), 3, "moderate", 5) == rows
    assert searched == expected


@pytest.mark.parametrize(("region", "brave", "serper"), [
    ("uk-en", {"country": "GB"}, {"gl": "gb", "hl": "en"}),
    ("jp-jp", {"country": "JP"}, {"gl": "jp", "hl": "ja"}),
    ("wt-wt", {}, {}),
    (None, {}, {}),
])
def test_region_codes_for_api_providers(region, brave, serper):
    assert web._brave_preferences(region, None) == brave
    assert web._serper_preferences(region) == serper


@pytest.mark.parametrize(("query", "profile"), [
    ("lawn mower", "balanced"), ("open source resource", "balanced"), ("website: bauen", "balanced"),
    ("new law", "strict_factual"), ("Grundgesetz artikel 1", "strict_factual"), ("phone:123", "osint"),
])
def test_automatic_profile_matches_words(query, profile):
    assert resolve_ranking_profile(query, "auto") == profile


def test_unknown_region_values_stay_in_the_query():
    assert resolve_query_settings("github lang:python parser")[0] == "github lang:python parser"
    assert resolve_query_settings("news lang:en country:fr")[:2] == ("news", "fr-fr")


def test_contact_pages_and_links():
    links = ["https://a.de/%C3%BCber-uns", "https://a.de/ueber-uns", "https://a.de/unser-team"]
    links += ["https://a.de/de-ueber-uns.html", "https://a.de/en/about"]
    others = ["https://a.de/steam", "https://a.de/tuberkulose", "https://a.de/Abkommen_über_Berlin", "https://a.de/all-about-cats"]
    assert find_contact_pages([*links, *others]) == links
    assert extract_links('<a href="https://example.com/x">x</a>', "https://EXAMPLE.com/") == ["https://example.com/x"]


@pytest.mark.parametrize("key", ["domain", "ip", "social"])
def test_denied_further_values_show_the_reason(key):
    denied = {"error": "Query not allowed", "reason": "Rate limit"}
    text = "\n".join(_format_intelligence_sections({"intelligence": {f"{key}_batch": [denied]}}))
    assert "Query not allowed: Rate limit" in text


@pytest.mark.parametrize(("text", "expected"), [
    ("Username: bob", "bob"), ("check user:@bob now", "bob"), ("@bob", "bob"),
    ("user: john doe", "john doe"), ("john_doe", "john_doe"),
    ("company profile: history", None), ("user:bob@acme.com", None), ("2026", None), ("3.14", None),
])
def test_social_handles(text, expected):
    tool = object.__new__(OSINTTool)
    assert tool._is_username_query(text) is (expected is not None)
    if expected:
        tool.social_intel = SimpleNamespace(analyze=Mock(return_value={}))
        tool._social_text_search(text)
        tool.social_intel.analyze.assert_called_once_with(expected)


def _page(body: bytes, content_type: str = "text/html") -> requests.Response:
    response = requests.Response()
    response._content, response.status_code, response.url = body, 200, "https://x.example/a"
    response.headers["Content-Type"] = content_type
    response.encoding = requests.utils.get_encoding_from_headers(response.headers)
    return response


@pytest.mark.parametrize(("body", "content_type"), [
    ("Über €".encode(), "text/html"),
    ("\ufeffÜber €".encode(), "text/plain"),
    ("Über €".encode("cp1252"), "text/html"),
    ("Über €".encode("cp1252"), "text/html; charset=windows-1252"),
    ('<meta charset="iso-8859-1">Über €'.encode("cp1252"), "text/html"),
    ('<meta charset="iso-8859-15">Über €'.encode("iso-8859-15"), "text/html"),
    ('<meta charset="punycode">Über €'.encode(), "text/html"),
    ('<meta charset="no-such-charset">Über €'.encode(), "text/html"),
])
def test_page_encoding_without_charset_header(body, content_type):
    assert response_text(_page(body, content_type)).rpartition(">")[2] == "Über €"


def test_plain_text_pages_are_readable(monkeypatch):
    monkeypatch.setattr(page_reader, "is_url_not_blacklisted", lambda url: True)
    monkeypatch.setattr(page_reader, "safe_get", lambda *a, **k: _page("Größe: 5".encode(), "text/plain"))
    assert "Größe: 5" in page_reader.read_page("https://x.example/a")
    monkeypatch.setattr(page_reader, "safe_get", lambda *a, **k: _page(b"%PDF", "application/pdf"))
    assert page_reader.read_page("https://x.example/a") is None


def test_base_tag_moves_relative_links_but_not_the_domain_filter():
    page = '<base href="{}"><a href="k">k</a>'
    assert extract_links(page.format("/docs/"), "https://x.example/a") == ["https://x.example/docs/k"]
    assert extract_links(page.format("https://other.example/"), "https://x.example/a") == []


def test_contact_pages_load_together_and_keep_their_order(monkeypatch):
    together = Barrier(3, timeout=5)

    def fetch(url, **kwargs):
        together.wait()
        if url.endswith("imprint"):
            raise requests.ConnectionError
        return _page(f"<p>{url.rpartition('/')[2]}@x.example</p>".encode())

    monkeypatch.setattr(page_reader, "safe_get", fetch)
    links = [f"https://x.example/{name}" for name in ("kontakt", "imprint", "impressum")]
    found = page_reader.search_contact_info("https://x.example/", main_html="<p>x</p>", links=links)
    assert found["emails"] == ["kontakt@x.example", "impressum@x.example"]
    assert found["pages_checked"] == ["https://x.example/", links[0], links[2]]


@pytest.mark.parametrize(("page", "loaded"), [
    ("<p>a@x.example Tel: +49 511 5352000</p>", 0), ("<p>a@x.example</p>", 1),
])
def test_complete_contact_page_needs_no_others(monkeypatch, page, loaded):
    fetch = Mock(return_value=None)
    monkeypatch.setattr(page_reader, "safe_get", fetch)
    page_reader.search_contact_info("https://x.example/impressum", main_html=page, links=["https://x.example/kontakt"])
    assert fetch.call_count == loaded


def test_wikipedia_failure_is_not_reported_as_a_missing_article(monkeypatch):
    def search(subject, lang):
        if lang in down:
            raise requests.ConnectionError
        return ["Turing"] if article else []

    page = WikiPage("Turing", "https://en.wikipedia.org/wiki/Turing", "text", False, ())
    monkeypatch.setattr(wiki_lookup, "wiki_search", search)
    monkeypatch.setattr(wiki_lookup, "wiki_page", lambda *a, **k: page)
    down, article = {"de"}, True
    assert "Wikipedia (en): Turing" in wiki_lookup.wiki_lookup("Turing")
    article = False
    with pytest.raises(requests.ConnectionError):
        wiki_lookup.wiki_lookup("Turing")
    down = set()
    assert wiki_lookup.wiki_lookup("Turing") is None


@pytest.mark.parametrize(("replies", "requests_sent", "error"), [
    (["ratelimited", None], 2, None), (["ratelimited"] * 2, 2, "ratelimited"), (["badvalue"], 1, "badvalue"),
])
def test_busy_wikipedia_is_asked_once_more(monkeypatch, replies, requests_sent, error):
    bodies = [{"error": {"code": code}} if code else {"query": {"search": [{"title": "Turing"}]}} for code in replies]
    send = Mock(side_effect=[Mock(status_code=200, json=Mock(return_value=body)) for body in bodies])
    monkeypatch.setattr(wikimedia, "request_provider", send)
    monkeypatch.setattr(wikimedia.time, "sleep", lambda seconds: None)
    if error:
        with pytest.raises(ValueError, match=error):
            wikimedia.wiki_search("Turing")
    else:
        assert wikimedia.wiki_search("Turing") == ["Turing"]
    assert send.call_count == requests_sent


@pytest.mark.parametrize(("value", "expected"), [("5", 5), (7, 7), (None, 10), (0, 10), (2.5, 10), (True, 10), ("x", 10)])
def test_hand_edited_search_settings(value, expected):
    options = search_options({"search": {"max_results": value, "region": None, "safesearch": None}})
    assert (options["max_results"], options["region"], options["safesearch"]) == (expected, "de-de", "moderate")


def test_quoted_phrase_counts_as_exact_match():
    rows = [{"title": "Max and Erika Mustermann", "url": "https://a.example", "snippet": "mustermann max"},
            {"title": "Max Mustermann", "url": "https://b.example", "snippet": ""}]
    assert rerank_results('"Max Mustermann"', rows)[0] is rows[1]


def test_repeated_breach_import_adds_only_missing_addresses(tmp_path):
    source, index = tmp_path / "list.txt", tmp_path / "index.db"
    source.write_text("ada@example.test:x\n", encoding="utf-8-sig")
    assert import_file(source, index) == (1, 1)
    source.write_text("ada@example.test:x\nbob@example.test:y\n", encoding="utf-8")
    assert import_file(source, index) == (2, 1)
    with closing(sqlite3.connect(index)) as db:
        assert db.execute("SELECT COUNT(*) FROM breaches").fetchone() == (2,)


def test_exact_terms_lift_a_passage_without_changing_its_distance(tmp_path):
    vectors = {"set tor_mode=1": [0.8, 0.6], "other": [0.9, 0.436]}
    index = VectorIndex(tmp_path, "docs", lambda texts: np.array([vectors.get(text, [1, 0]) for text in texts]))
    index.add(documents=list(vectors), metadatas=[None, None], ids=["exact", "close"])
    assert index.query(query_texts=["what is tor mode"], n_results=2)["ids"] == [["close", "exact"]]
    hits = index.query(query_texts=["what is TOR_MODE?"], n_results=2)
    assert hits["ids"] == [["exact", "close"]]
    assert hits["distances"][0][0] == pytest.approx(0.2, abs=1e-6)


def _named_encoder(name, dimension):
    encode = Mock(side_effect=lambda texts: np.ones((len(texts), dimension)))
    encode.name, encode.fits = name, lambda text: True
    return encode


def test_changing_the_model_encodes_stored_documents_again(tmp_path):
    first, second = _named_encoder("all-MiniLM-L6-v2", 2), _named_encoder("ollama:other", 3)
    index = VectorIndex(tmp_path, "docs", first)
    index.add(documents=["one", "two"], metadatas=[None, None], ids=["1", "2"])
    index.upload_part(UploadPart("open.txt", "me", "started", 0, 2, None), max_passages=10)

    changed = VectorIndex(tmp_path, "docs", second)
    second.side_effect = ConnectionError
    with pytest.raises(ConnectionError):
        changed.query(query_texts=["x"], n_results=5)
    assert index.query(query_texts=["x"], n_results=5)["ids"] == [["1", "2"]]  # an outage loses nothing
    assert first.call_count == 3

    second.side_effect = lambda texts: np.ones((len(texts), 3))
    assert changed.query(query_texts=["x"], n_results=5)["documents"] == [["one", "two"]]
    calls = second.call_count
    changed.query(query_texts=["x"], n_results=5)
    assert second.call_count == calls + 1  # only the question
    changed.add(documents=["three"], metadatas=[None], ids=["3"])
    assert changed.count() == 3


def test_index_stays_usable_while_documents_are_encoded_again(tmp_path):
    VectorIndex(tmp_path, "docs", _named_encoder("all-MiniLM-L6-v2", 2)).add(
        documents=["one"], metadatas=[None], ids=["1"],
    )
    encode = _named_encoder("ollama:other", 3)
    index = VectorIndex(tmp_path, "docs", encode)

    def write_meanwhile(texts):
        with closing(sqlite3.connect(index.path, timeout=0)) as db:
            db.execute("BEGIN IMMEDIATE")
        return np.ones((len(texts), 3))

    encode.side_effect = write_meanwhile
    assert index.query(query_texts=["x"], n_results=1)["ids"] == [["1"]]


def test_two_processes_with_different_models_do_not_undo_each_other(tmp_path):
    VectorIndex(tmp_path, "docs", _named_encoder("all-MiniLM-L6-v2", 2)).add(
        documents=["one"], metadatas=[None], ids=["1"],
    )
    first, second = _named_encoder("ollama:first", 3), _named_encoder("ollama:second", 3)
    index, other = VectorIndex(tmp_path, "docs", first), VectorIndex(tmp_path, "docs", second)

    def switch_meanwhile(texts):
        if texts == ["one"]:
            other.query(query_texts=["x"], n_results=1)
        return np.ones((len(texts), 3))

    first.side_effect = switch_meanwhile
    with pytest.raises(RuntimeError, match="different embedding model"):
        index.query(query_texts=["x"], n_results=1)
    assert other.query(query_texts=["x"], n_results=1)["ids"] == [["1"]]


def test_missing_ollama_model_is_named_in_the_log(monkeypatch, caplog):
    missing = _page(b"{}", "application/json")
    missing.status_code, missing.raw = 404, Mock()
    monkeypatch.setattr(OllamaSession, "post", lambda *args, **kwargs: missing)
    with pytest.raises(EmbeddingUnavailable):
        OllamaEncoder("http://127.0.0.1:11434", "multi")(["private question"])
    assert "The model is not installed" in caplog.text
    assert "private question" not in caplog.text


def test_index_without_encoder_column_is_upgraded(tmp_path):
    index = VectorIndex(tmp_path, "docs", _named_encoder("all-MiniLM-L6-v2", 2))
    index.add(documents=["one"], metadatas=[None], ids=["1"])
    with closing(sqlite3.connect(index.path)) as db:
        db.execute("ALTER TABLE collections DROP COLUMN encoder")
        db.commit()
    encode = _named_encoder("all-MiniLM-L6-v2", 2)
    assert VectorIndex(tmp_path, "docs", encode).query(query_texts=["x"], n_results=1)["ids"] == [["1"]]
    assert encode.call_count == 1


def test_ollama_encoder_batches_and_checks_replies(monkeypatch):
    sent = []
    bad_reply = None

    def post(self, url, json, timeout):
        sent.append((url, json["model"], len(json["input"])))
        payload = {"embeddings": [[1.0, 0.0]] * len(json["input"])} if bad_reply is None else bad_reply
        return _page(dumps(payload).encode(), "application/json")

    monkeypatch.setattr(OllamaSession, "post", post)
    encode = OllamaEncoder("http://127.0.0.1:11434/", "multi")

    assert len(encode(["x"] * 20)) == 20
    assert sent == [("http://127.0.0.1:11434/api/embed", "multi", 16), ("http://127.0.0.1:11434/api/embed", "multi", 4)]
    for bad_reply in (
        {"error": "x"}, {"embeddings": []}, {"embeddings": [["a"], [0]]},
        {"embeddings": [[], [0]]}, {"embeddings": [[10**400], [0]]}, {"embeddings": [[1, 0], [1]]},
    ):
        with pytest.raises(EmbeddingUnavailable):
            encode(["x", "y"])


@pytest.mark.parametrize(("config", "name", "url"), [
    ({}, None, None),
    ({"rag": {"embedding_model": "nomic-embed-text", "ollama_embedding_model": " "}}, None, None),
    ({"rag": {"ollama_embedding_model": "m"}, "llm": {"base_url": "http://box:1"}}, "ollama:m", "http://box:1/api/embed"),
    ({"rag": {"ollama_embedding_model": "m"}, "llm": {"provider": "openai", "base_url": "https://cloud.example"}},
     "ollama:m", "http://127.0.0.1:11434/api/embed"),
])
def test_only_the_new_setting_selects_an_ollama_model(config, name, url):
    encoder = configured_encoder(config)
    assert (getattr(encoder, "name", None), getattr(encoder, "_url", None)) == (name, url)


@pytest.mark.parametrize(("llm", "unloaded"), [
    ({"unload_on_exit": True}, True),
    ({}, False),
    ({"unload_on_exit": True, "keep_alive": -1}, False),
])
def test_embedding_model_follows_unload_on_exit(monkeypatch, llm, unloaded):
    sent = []

    def post(self, url, json, timeout):
        sent.append((url, json))
        reply = {"embeddings": [[1.0, 0.0]]} if url.endswith("/embed") else {"done": True}
        return _page(dumps(reply).encode(), "application/json")

    monkeypatch.setattr(llm_client, "_pending_unloads", {})
    monkeypatch.setattr(OllamaSession, "post", post)
    encoder = configured_encoder({"rag": {"ollama_embedding_model": "m"}, "llm": {"base_url": "http://box:1", **llm}})
    llm_client.unload_used_models()
    assert sent == []  # not used yet
    encoder(["x"])
    llm_client.unload_used_models()
    assert sent[1:] == ([("http://box:1/api/generate", {"model": "m", "keep_alive": 0})] if unloaded else [])


def test_dense_passages_are_divided_until_the_encoder_reads_them(tmp_path):
    class Encoder:
        def fits(self, text):
            return len(text) <= 300

        def __call__(self, texts):
            return np.ones((len(texts), 2))

    index = VectorIndex(tmp_path, "docs", Encoder())
    words = [f"word{number}" for number in range(200)]
    index.upload_part(UploadPart("a.txt", "me", " ".join(words), 0, 1, None), max_passages=100)
    stored = index.query(query_texts=["x"], n_results=100)["documents"][0]
    assert all(len(text) <= 300 for text in stored)
    assert set(" ".join(stored).split()) == set(words)


def test_empty_suggestions_have_no_heading():
    assert _format_intelligence_sections({"suggestions": {"entity_type": "ip", "variations": [], "operators": {}}}) == []


def test_index_ranks_filters_and_skips_stored_documents(tmp_path):
    vectors = {"x": [1, 0], "near": [1, 0.1], "far": [-1, 0], "side": [0, 1]}
    encode = Mock(side_effect=lambda texts: np.array([vectors[text] for text in texts]))
    index = VectorIndex(tmp_path, "docs", encode)
    rows = {"documents": ["far", "side", "near"], "metadatas": [{"n": 1}, {"n": 2}, None], "ids": ["a", "b", "c"]}
    index.add(**rows)
    index.add(**rows)
    assert encode.call_count == 1

    hits = index.query(query_texts=["x"], n_results=2)
    assert hits["ids"] == [["c", "b"]] and hits["documents"] == [["near", "side"]]
    assert hits["metadatas"] == [[{}, {"n": 2}]]
    assert hits["distances"][0] == pytest.approx([1 - 1 / 1.01 ** 0.5, 1], abs=1e-6)
    assert index.query(query_texts=["x"], n_results=5, where={"n": {"$gt": 0}})["ids"] == [["b", "a"]]
    assert index.query(query_texts=["x"], n_results=5, where={"n": 9})["ids"] == [[]]
