"""Helpers introduced by the second entry-point refactoring round."""
import importlib.util
from pathlib import Path

from api import dependencies
from api.validation import _bad_request
from cli import providers

_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def _load_script(name: str):
    spec = importlib.util.spec_from_file_location(f"_script_{name}", _SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_configured_provider_falls_back_to_default():
    assert providers.configured_provider({}) == providers.DEFAULT_PROVIDER
    assert providers.configured_provider({"llm": {}}) == providers.DEFAULT_PROVIDER
    assert providers.configured_provider({"llm": {"provider": "groq"}}) == "groq"


def test_recent_stamps_keeps_only_the_sliding_window():
    now = 1000.0
    counts = {"a": [now - dependencies._WINDOW_SECONDS, now - 1, now]}
    assert dependencies._recent_stamps(counts, "a", now) == [now - 1, now]
    assert dependencies._recent_stamps(counts, "missing", now) == []


def test_unauthorized_and_bad_request_shapes():
    unauthorized = dependencies._unauthorized()
    assert unauthorized.status_code == 401
    assert unauthorized.detail == "Invalid or missing API key"
    assert unauthorized.headers == {"WWW-Authenticate": "ApiKey"}
    assert _bad_request("nope").status_code == 400


def test_check_issues_filters_false_positives_and_tests():
    def result(rule, uri, level="error"):
        location = {"physicalLocation": {"artifactLocation": {"uri": uri}, "region": {"startLine": 7}}}
        return {"level": level, "ruleId": rule, "locations": [location]}

    data = {"runs": [{"results": [
        result("py/x", "core/a.py"),
        result("py/weak-sensitive-data-hashing", "core/a.py"),
        result("py/y", "tests/a.py"),
        result("py/z", "core/b.py", level="warning"),
        {"level": "error", "ruleId": "py/no-location", "locations": []},
    ]}]}
    check_issues = _load_script("check_issues")
    assert check_issues.relevant_issues(data) == [("py/x", "core/a.py", 7), ("py/no-location", "", None)]
    assert check_issues.relevant_issues({}) == []


def test_extract_all_functions_records_sync_and_async(tmp_path):
    source = tmp_path / "sample.py"
    source.write_text(
        'class A(Base):\n    """Doc A.\n\n    More."""\n'
        '    async def run(self, x) -> int:\n        """Run it."""\n'
        'def plain(a, b):\n    pass\n',
        encoding="utf-8",
    )
    functions, classes = _load_script("extract_all_functions").extract_from_file(source)
    assert classes == [{"name": "A", "bases": ["Base"], "docstring": "Doc A.", "lineno": 1}]
    assert [(f["name"], f["is_async"], f["class"], f["return_type"], f["docstring"]) for f in functions] == [
        ("run", True, "A", " -> int", "Run it."),
        ("plain", False, None, "", ""),
    ]
