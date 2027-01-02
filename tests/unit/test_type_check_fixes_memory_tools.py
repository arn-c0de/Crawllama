"""Failures that the first type check of tools/ and utils/ pointed at."""
import pytest

from tools.rag import RAGManager
from utils.redis_rate_limiter import RedisRateLimiter, _BucketState


def test_closed_index_fails_by_name_for_source_listing_and_removal(tmp_path):
    manager = RAGManager(str(tmp_path / "index"), embedding_function=lambda texts: [[1.0] for _ in texts])
    manager.close()

    # Both raise on errors by design; a closed index raised AttributeError on None.
    with pytest.raises(RuntimeError, match="Local index not available"):
        manager.list_sources()
    with pytest.raises(RuntimeError, match="Local index not available"):
        manager.remove_source("a.txt")


def test_allowed_request_reports_a_reset_time_when_the_bucket_does_not_refill():
    # refill_rate <= 0 (zero limit or negative window) has no "time until full"
    state = _BucketState(
        key="k", user_id="u", endpoint="e", limit=5, window=60, current_time=1000.0, tokens=3.0, refill_rate=0.0,
    )

    allowed, info = RedisRateLimiter._allow_request(state)

    assert allowed is True
    assert info == {"remaining": 2, "reset_at": 1060, "retry_after": 0}
