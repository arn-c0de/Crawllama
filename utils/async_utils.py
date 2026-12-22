"""Async utilities for improved performance and concurrency."""
import asyncio
import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from typing import Any

import aiohttp

from utils import tor_mode
from utils.units import mb_to_bytes
from utils.validators import validate_url_ssrf_safe_pinned

logger = logging.getLogger("crawllama")

# Read direct (non-SafeFetcher) responses in chunks of this size
_READ_CHUNK_SIZE = 8192


def _fetch_result(
    url: str,
    content: str | None = None,
    status: int | None = None,
    headers: dict[str, str] | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    """Build a fetch result; every result carries the same keys."""
    return {"url": url, "content": content, "status": status, "headers": headers or {}, "error": error}


class AsyncFetcher:
    """Async HTTP fetcher for parallel requests."""

    def __init__(
        self,
        timeout: int = 30,
        max_concurrent: int = 10,
        headers: dict[str, str] | None = None,
        use_safe_fetcher: bool = True,
        max_size_mb: int = 50,
        allow_redirects: bool = False
    ):
        """
        Initialize async fetcher.

        Args:
            timeout: Request timeout in seconds
            max_concurrent: Maximum concurrent requests
            headers: Default headers for requests
        """
        self.timeout = aiohttp.ClientTimeout(total=timeout)
        self.max_concurrent = max_concurrent
        self.max_size_mb = max_size_mb
        self.headers = headers or {
            "User-Agent": "CrawlLama/1.0 (Educational Web Crawler)"
        }
        self.use_safe_fetcher = use_safe_fetcher
        self.allow_redirects = allow_redirects

        self._semaphore = asyncio.Semaphore(max_concurrent)
        logger.info(f"Async fetcher initialized (max_concurrent={max_concurrent})")

    def _safe_fetch_sync(self, url: str) -> dict[str, Any]:
        """Run SafeFetcher in a thread-safe sync context."""
        from utils.safe_fetch import get_safe_fetcher

        fetcher = get_safe_fetcher()
        response = fetcher.get(
            url,
            timeout=int(self.timeout.total),
            headers=self.headers,
            max_size_mb=self.max_size_mb,
            allow_redirects=self.allow_redirects if self.use_safe_fetcher else False,
            allow_client_errors=not self.use_safe_fetcher,
        )

        if response is None:
            return _fetch_result(url, error="Fetch failed")

        return _fetch_result(url, response.text, response.status_code, dict(response.headers))

    async def fetch_one(
        self,
        session: aiohttp.ClientSession | None,
        url: str
    ) -> dict[str, Any]:
        """
        Fetch single URL asynchronously.

        Args:
            session: Aiohttp client session
            url: URL to fetch

        Returns:
            Dictionary with url, content, status, headers, error
        """
        async with self._semaphore:
            try:
                logger.debug(f"Fetching: {url}")

                if self.use_safe_fetcher or tor_mode.is_tor_enabled():
                    return await asyncio.to_thread(self._safe_fetch_sync, url)

                if session is None:
                    raise ValueError("Session is required when use_safe_fetcher is False")

                # Validate the final prepared request, after session middleware.
                # Preserve the logical URL for cookies, Host and TLS while the
                # connector dials only the address approved by validation.
                async def pin_destination(request, handler):
                    target = request.url
                    safe, error, address = await asyncio.to_thread(
                        validate_url_ssrf_safe_pinned, str(target), check_dns_rebinding=True
                    )
                    if not safe:
                        raise ValueError(f"SSRF protection: {error}")
                    if address is None:
                        raise ValueError("Missing validated destination address")
                    request.server_hostname = target.raw_host
                    request.url = target.with_host(address)
                    return await handler(request)

                middlewares = (*session._middlewares, pin_destination)
                async with session.get(
                    url, timeout=self.timeout, allow_redirects=False, middlewares=middlewares
                ) as response:
                    max_size_bytes = mb_to_bytes(self.max_size_mb)
                    content_length = response.headers.get("Content-Length")
                    # A malformed header is ignored: the streamed size check
                    # below still enforces the limit.
                    if content_length and content_length.strip().isdigit() \
                            and int(content_length) > max_size_bytes:
                        raise ValueError("Response exceeds configured size limit")

                    body = bytearray()
                    async for chunk in response.content.iter_chunked(_READ_CHUNK_SIZE):
                        body.extend(chunk)
                        if len(body) > max_size_bytes:
                            raise ValueError("Response exceeds configured size limit")
                    content = bytes(body).decode(response.charset or "utf-8", errors="replace")

                    return _fetch_result(url, content, response.status, dict(response.headers))

            except TimeoutError:
                logger.warning(f"Timeout fetching {url}")
                return _fetch_result(url, error="Timeout")

            except Exception as e:
                logger.error(f"Error fetching {url}: {e}")
                return _fetch_result(url, error=str(e))

    async def fetch_many(
        self,
        urls: list[str],
        return_dict: bool = False
    ) -> list[dict[str, Any]]:
        """
        Fetch multiple URLs asynchronously.

        Args:
            urls: List of URLs to fetch
            return_dict: Return as dict keyed by URL

        Returns:
            List or dict of fetch results
        """
        logger.info(f"Async fetching {len(urls)} URLs")
        start_time = time.time()

        if self.use_safe_fetcher or tor_mode.is_tor_enabled():
            tasks = [self.fetch_one(None, url) for url in urls]
            results = await asyncio.gather(*tasks)
        else:
            async with aiohttp.ClientSession(
                headers=self.headers
            ) as session:
                tasks = [self.fetch_one(session, url) for url in urls]
                results = await asyncio.gather(*tasks)

        elapsed = time.time() - start_time
        success_count = sum(1 for r in results if r["error"] is None)

        logger.info(f"Async fetch complete: {success_count}/{len(urls)} successful in {elapsed:.2f}s")

        if return_dict:
            return {r["url"]: r for r in results}

        return results

    def fetch_urls_sync(self, urls: list[str]) -> list[dict[str, Any]]:
        """
        Synchronous wrapper for async fetch.

        Args:
            urls: URLs to fetch

        Returns:
            List of fetch results
        """
        return run_async(self.fetch_many(urls))


class AsyncSearchAggregator:
    """Aggregate search results from multiple sources asynchronously."""

    def __init__(self, max_concurrent: int = 5):
        """
        Initialize search aggregator.

        Args:
            max_concurrent: Maximum concurrent searches
        """
        self.max_concurrent = max_concurrent
        self._semaphore = asyncio.Semaphore(max_concurrent)

    async def search_one(
        self,
        search_func: Callable[[str], str],
        query: str,
        source_name: str
    ) -> dict[str, Any]:
        """
        Perform single async search.

        Args:
            search_func: Search function (will be run in executor)
            query: Search query
            source_name: Name of search source

        Returns:
            Search result dict
        """
        async with self._semaphore:
            try:
                logger.debug("Searching %s", source_name)

                # Run blocking search function in executor
                result = await asyncio.to_thread(search_func, query)

                return {
                    "source": source_name,
                    "query": query,
                    "result": result,
                    "error": None
                }

            except Exception as e:
                logger.error(f"Search error ({source_name}): {e}")
                return {
                    "source": source_name,
                    "query": query,
                    "result": None,
                    "error": str(e)
                }

    async def aggregate_searches(
        self,
        query: str,
        search_sources: dict[str, Callable[[str], str]]
    ) -> dict[str, Any]:
        """
        Aggregate searches from multiple sources.

        Args:
            query: Search query
            search_sources: Dict of source_name -> search_function

        Returns:
            Aggregated results
        """
        logger.info(f"Aggregating searches from {len(search_sources)} sources")

        tasks = [
            self.search_one(func, query, name)
            for name, func in search_sources.items()
        ]

        results = await asyncio.gather(*tasks)

        # Separate successful and failed results
        successful = [r for r in results if r["error"] is None]
        failed = [r for r in results if r["error"] is not None]

        return {
            "query": query,
            "successful": successful,
            "failed": failed,
            "total_sources": len(search_sources),
            "success_count": len(successful)
        }

    def aggregate_sync(
        self,
        query: str,
        search_sources: dict[str, Callable[[str], str]]
    ) -> dict[str, Any]:
        """
        Synchronous wrapper for aggregate searches.

        Args:
            query: Search query
            search_sources: Search sources dict

        Returns:
            Aggregated results
        """
        return run_async(self.aggregate_searches(query, search_sources))


class AsyncBatchProcessor:
    """Process items in async batches."""

    def __init__(self, batch_size: int = 10, max_concurrent: int = 5):
        """
        Initialize batch processor.

        Args:
            batch_size: Items per batch
            max_concurrent: Max concurrent tasks
        """
        self.batch_size = batch_size
        self.max_concurrent = max_concurrent

    async def process_batch(
        self,
        items: list[Any],
        process_func: Callable[[Any], Any],
        show_progress: bool = True
    ) -> list[Any]:
        """
        Process items in async batches.

        Args:
            items: Items to process
            process_func: Processing function
            show_progress: Log progress

        Returns:
            List of results
        """
        total = len(items)
        logger.info(f"Processing {total} items in async batches")

        all_results = []
        loop = asyncio.get_running_loop()

        # One executor for the whole run, not one per batch
        with ThreadPoolExecutor(max_workers=self.max_concurrent) as executor:
            for i in range(0, total, self.batch_size):
                batch = items[i:i + self.batch_size]
                tasks = [
                    loop.run_in_executor(executor, copy_context().run, process_func, item)
                    for item in batch
                ]
                all_results.extend(await asyncio.gather(*tasks))

                if show_progress:
                    logger.info(f"Progress: {min(i + self.batch_size, total)}/{total}")

        return all_results

    def process_sync(
        self,
        items: list[Any],
        process_func: Callable[[Any], Any]
    ) -> list[Any]:
        """
        Synchronous wrapper for batch processing.

        Args:
            items: Items to process
            process_func: Processing function

        Returns:
            List of results
        """
        return run_async(self.process_batch(items, process_func))


async def async_timeout(coro, timeout: float):
    """
    Run coroutine with timeout.

    Args:
        coro: Coroutine to run
        timeout: Timeout in seconds

    Returns:
        Result or None on timeout
    """
    try:
        return await asyncio.wait_for(coro, timeout=timeout)
    except TimeoutError:
        logger.warning(f"Async operation timed out after {timeout}s")
        return None


def run_async(coro):
    """
    Run a coroutine to completion from synchronous code.

    Uses ``asyncio.run()`` (fresh loop, closed cleanly). If an event loop is
    already running in the current thread, ``asyncio.run()`` cannot be used
    there, so the coroutine runs on its own loop in a worker thread instead.
    Exceptions raised by the coroutine propagate unchanged.

    Args:
        coro: Coroutine to run

    Returns:
        Coroutine result
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    with ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(copy_context().run, asyncio.run, coro).result()
