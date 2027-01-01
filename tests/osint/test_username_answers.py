"""Username scans: a refused request is neither a hit nor a miss."""
from types import SimpleNamespace

import pytest

from core.agent import osint_entity_flow
from core.agent.osint_entity_flow import EntityOSINTMixin
from core.memory.store import MemoryStore
from core.osint.social_intel import SocialIntelligence


def _intel(status, final_url=None, robots=True):
    intel = SocialIntelligence()
    intel.linkedin_api_ready = False
    intel._robots = SimpleNamespace(can_fetch=lambda url: robots)

    def reply(url, **kwargs):
        code = status(url) if callable(status) else status
        return code and SimpleNamespace(status_code=code, url=final_url or url, text="<title>Alice</title>")

    intel._fetcher = SimpleNamespace(head=reply, get=reply)
    return intel


@pytest.mark.parametrize(("status", "final_url", "robots", "outcome"), [
    (200, None, True, "platforms_found"),
    (404, None, True, "platforms_not_found"),
    (403, None, True, "platforms_unchecked"),
    (429, None, True, "platforms_unchecked"),
    (999, None, True, "platforms_unchecked"),
    (None, None, True, "platforms_unchecked"),
    (200, None, False, "platforms_unchecked"),
    (200, "https://github.com/login?next=/alice", True, "platforms_unchecked"),
    (200, "https://github.com/Alice/", True, "platforms_found"),
    # Only the mirror denies the profile
    (lambda url: 404 if "nitter" in url or "x.com" in url else 403, None, True, "platforms_unchecked"),
])
async def test_answers_are_classified(status, final_url, robots, outcome):
    platform = "twitter" if callable(status) else "github"
    result = await _intel(status, final_url, robots).analyze_username("alice", [platform])
    lists = ("platforms_found", "platforms_not_found", "platforms_unchecked")
    assert [name for name in lists if result[name]] == [outcome]
    assert result["summary"]["total_platforms_checked"] == (outcome != "platforms_unchecked")


def test_report_names_platforms_without_answer():
    flow = EntityOSINTMixin()
    flow.agent = SimpleNamespace(session=SimpleNamespace())
    intel = _intel(403)
    report = "\n".join(flow._process_username_intelligence("alice", intel))
    assert "not found on any platform" not in report
    assert "No answer from:** twitter" in report


def test_failed_lookups_keep_stored_details(tmp_path, monkeypatch):
    store = MemoryStore(str(tmp_path / "memory.json"))
    monkeypatch.setattr(osint_entity_flow, "get_memory_store", lambda: store)
    flow = EntityOSINTMixin

    flow._remember_domain({"domain": "x.example", "ips": ["192.0.2.1"], "confidence": 0.9}, "x.example")
    flow._remember_domain({"domain": "x.example", "ips": [], "confidence": 0.2}, "x.example")
    stored = store.data["domains"][0]["metadata"]
    assert (stored["ips"], stored["confidence"]) == (["192.0.2.1"], 0.9)

    flow._remember_ip({"ip": "192.0.2.1", "geolocation": {"city": "Berlin"}, "confidence_score": 0.8}, "192.0.2.1")
    flow._remember_ip({"ip": "192.0.2.1", "geolocation": {}, "confidence_score": 0.1}, "192.0.2.1")
    stored = store.data["ips"][0]["metadata"]
    assert (stored["geolocation"], stored["confidence"]) == ({"city": "Berlin"}, 0.8)

    github, reddit = {"platform": "github"}, {"platform": "reddit"}
    flow._remember_username("alice", [github, reddit], 100)
    flow._remember_username("alice", [github], 100, ["reddit"])
    assert store.data["usernames"][0]["metadata"]["platforms"] == ["github", "reddit"]
    flow._remember_username("alice", [github], 50)
    assert store.data["usernames"][0]["metadata"]["platforms"] == ["github"]
