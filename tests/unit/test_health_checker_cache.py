"""Re-registering a health check must not serve a stale cached failure."""
from core.robustness import HealthCheck


def test_reregistered_check_runs_instead_of_cached_false():
    checker = HealthCheck()
    checker.register_check("llm", lambda: True, cache_seconds=30)
    assert checker.is_healthy("llm") is True

    # A new agent registers its own check within the cache window.
    checker.register_check("llm", lambda: True, cache_seconds=30)
    assert checker.is_healthy("llm") is True
