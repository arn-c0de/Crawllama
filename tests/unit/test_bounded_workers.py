"""Regression cases for bounded worker dispatch and request context."""
import asyncio
from contextvars import ContextVar
from threading import Event

import pytest

from utils.async_utils import AsyncBatchProcessor, AsyncFetcher, AsyncSearchAggregator
from utils.parallel_search import ParallelSearchManager, compare_entities_parallel, parallel_map


@pytest.mark.parametrize("factory", [
    lambda: AsyncBatchProcessor(batch_size=-1),
    lambda: AsyncBatchProcessor(max_concurrent=0),
    lambda: AsyncFetcher(max_concurrent=0),
    lambda: AsyncSearchAggregator(max_concurrent=0),
    lambda: ParallelSearchManager(max_workers=0),
])
def test_invalid_limits_fail_before_dispatch(factory):
    with pytest.raises(ValueError):
        factory()


@pytest.mark.asyncio
async def test_batch_failure_does_not_run_remaining_items():
    seen = []

    def fail(value):
        seen.append(value)
        raise ValueError("failed")

    processor = AsyncBatchProcessor(batch_size=100, max_concurrent=1)
    with pytest.raises(ValueError, match="failed"):
        await processor.process_batch(list(range(100)), fail)
    assert seen == [0]


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["batch", "search", "fetch"])
async def test_cancelled_thread_retains_capacity_without_blocking_loop(operation, monkeypatch):
    loop = asyncio.get_running_loop()
    started, release, next_started = asyncio.Event(), Event(), asyncio.Event()

    def work(item):
        if item == "first":
            loop.call_soon_threadsafe(started.set)
            if not release.wait(2):
                loop.call_soon_threadsafe(next_started.set)
        else:
            loop.call_soon_threadsafe(next_started.set)
        return item

    batch = AsyncBatchProcessor(max_concurrent=1)
    search = AsyncSearchAggregator(max_concurrent=1)
    fetch = AsyncFetcher(max_concurrent=1)
    monkeypatch.setattr(fetch, "_safe_fetch_sync", work)

    async def dispatch(item):
        if operation == "batch":
            return await batch.process_batch([item], work)
        if operation == "fetch":
            return await fetch.fetch_one(None, item)
        return await search.search_one(work, item, "provider")

    first = asyncio.create_task(dispatch("first"))
    try:
        await asyncio.wait_for(started.wait(), 2)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        second = asyncio.create_task(dispatch("second"))
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(next_started.wait(), 0.1)
    finally:
        release.set()
    await asyncio.wait_for(second, 2)
    assert next_started.is_set()


@pytest.mark.asyncio
async def test_large_fetch_uses_bounded_number_of_tasks_and_keeps_order(monkeypatch):
    fetcher = AsyncFetcher(max_concurrent=3)
    counts = []
    baseline = len(asyncio.all_tasks())

    async def fake_fetch(session, url):
        counts.append(len(asyncio.all_tasks()) - baseline)
        await asyncio.sleep(0)
        return {"url": url, "error": None}

    monkeypatch.setattr(fetcher, "fetch_one", fake_fetch)
    urls = [str(i) for i in range(250)]
    assert [row["url"] for row in await fetcher.fetch_many(urls)] == urls
    assert max(counts) <= 3
    assert await fetcher.fetch_many([], return_dict=True) == {}


def test_search_aggregator_can_cross_successive_event_loops():
    search = AsyncSearchAggregator(max_concurrent=1)

    async def run():
        return await asyncio.gather(*(search.search_one(str, str(i), "test") for i in range(4)))

    assert asyncio.run(run()) == asyncio.run(run())


@pytest.mark.parametrize("mode", ["map", "timed", "search", "compare"])
def test_worker_context_is_copied_separately_for_each_item(mode):
    identity = ContextVar("identity", default="missing")
    identity.set("request")

    def read(_):
        prior = identity.get()
        identity.set("changed")
        return prior

    items = ["first", "second"]
    if mode == "search":
        result = ParallelSearchManager(max_workers=1).parallel_search("sample", items, read)
        values = list(result["aspect_results"].values())
    elif mode == "compare":
        result = compare_entities_parallel(items, read, ["aspect"])
        values = list(result["comparisons"]["aspect"].values())
    else:
        values = parallel_map(read, items, max_workers=1, timeout=1 if mode == "timed" else None)
    assert values == ["request", "request"]
    assert identity.get() == "request"


def test_empty_comparison_and_duplicate_aspects():
    assert compare_entities_parallel([], str, ["a"])["comparisons"] == {"a": {}}
    result = ParallelSearchManager().parallel_search("sample", ["one", "one"], str)
    assert result["total_aspects"] == result["aspects_completed"] == 1


def test_slow_aspect_does_not_get_extra_time_for_each_other_aspect():
    release = Event()

    def search(query):
        if query.endswith("slow"):
            release.wait(0.5)
            return "late"
        return "ready"

    try:
        aspects = ["slow", *(f"item{i}" for i in range(20))]
        result = ParallelSearchManager(max_workers=2, timeout=0.08).parallel_search("sample", aspects, search)
        assert result["aspect_results"]["slow"] is None
        assert result["aspects_completed"] == 20
        assert result["errors"] == ["Search timed out for aspect 'slow'"]
    finally:
        release.set()


def test_aspect_errors_preserve_input_order_and_logs_omit_query(caplog):
    import logging

    done = Event()

    def search(query):
        if query.endswith("first"):
            assert done.wait(2)
        else:
            done.set()
        raise RuntimeError("unavailable")

    with caplog.at_level(logging.DEBUG, logger="crawllama"):
        result = ParallelSearchManager().parallel_search("private phrase", ["first", "second"], search)
    assert result["errors"] == [
        "Search failed for aspect 'first': unavailable",
        "Search failed for aspect 'second': unavailable",
    ]
    assert "private phrase" not in caplog.text


def test_parallel_map_untimed_propagates_errors_timed_keeps_other_results():
    def process(value):
        if value == 2:
            raise RuntimeError("failed")
        return value

    with pytest.raises(RuntimeError, match="failed"):
        parallel_map(process, [1, 2, 3])
    assert parallel_map(process, [1, 2, 3], timeout=2) == [1, None, 3]
