"""Parallel search utilities for multi-aspect information gathering."""
import logging
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextvars import copy_context
from typing import Any

from utils.validators import sanitize_for_log_injection, validate_query

logger = logging.getLogger("crawllama")


def _dispatch(
    func: Callable, items: list, workers: int, *,
    batch_timeout: float | None = None, item_timeout: float | None = None,
) -> list[Future | None]:
    """Bound submissions, preserving positions for failed and timed-out work."""
    completed: list[Future | None] = [None] * len(items)
    deadline = time.monotonic() + batch_timeout if batch_timeout else None
    pending: dict[Future, tuple[int, float | None]] = {}
    executor = ThreadPoolExecutor(max_workers=workers)
    index = 0
    try:
        while True:
            while index < len(items) and len(pending) < workers:
                now = time.monotonic()
                if deadline is not None and now >= deadline:
                    break
                expires = deadline if item_timeout is None else now + item_timeout
                task = executor.submit(copy_context().run, func, items[index])
                pending[task] = (index, expires)
                index += 1
            if not pending:
                break
            # Deadlines increase in submission order, or are identical for a batch.
            _, earliest = next(iter(pending.values()))
            delay = None if earliest is None else max(0, earliest - time.monotonic())
            ready, _ = wait(pending, timeout=delay, return_when=FIRST_COMPLETED)
            for task in ready:
                position, _ = pending.pop(task)
                completed[position] = task
            now = time.monotonic()
            for task, (_, expires) in list(pending.items()):
                if expires is None or expires > now:
                    break
                pending.pop(task)
                # Running threads cannot be interrupted. Retire that slot so
                # no queued operation can start after this function returns.
                if not task.cancel():
                    workers -= 1
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
    return completed


class ParallelSearchManager:
    """Manager for parallel search operations across multiple aspects."""

    def __init__(self, max_workers: int = 4, timeout: float = 30):
        """
        Initialize parallel search manager.

        Args:
            max_workers: Maximum number of parallel workers
            timeout: Timeout per search task in seconds
        """
        if max_workers < 1:
            raise ValueError("max_workers must be positive")
        self.max_workers = max_workers
        self.timeout = timeout
        logger.info(f"Parallel search manager initialized (workers={max_workers})")

    def parallel_search(
        self,
        base_query: str,
        aspects: list[str],
        search_func: Callable[[str], str],
        combine_strategy: str = "concatenate"
    ) -> dict[str, Any]:
        """
        Perform parallel searches for different aspects of a query.

        Args:
            base_query: Base search query
            aspects: List of aspects to search (e.g., ["technical", "historical", "current"])
            search_func: Function to perform single search (takes query string, returns result)
            combine_strategy: How to combine results ("concatenate", "summarize")

        Returns:
            Dictionary with combined results and metadata
        """
        logger.info(f"Starting parallel search for {len(aspects)} aspects")
        start_time = time.monotonic()

        if not validate_query(base_query):
            raise ValueError("Invalid base query")

        # Create aspect-specific queries
        aspect_queries = {
            aspect: f"{base_query} {aspect}"
            for aspect in aspects
        }

        outcome = self._search_and_combine(aspect_queries, search_func, combine_strategy)

        elapsed = time.monotonic() - start_time
        logger.info(f"Parallel search completed in {elapsed:.2f}s")

        outcome["elapsed_time"] = elapsed
        outcome["aspects_completed"] = sum(r is not None for r in outcome["aspect_results"].values())
        outcome["total_aspects"] = len(aspect_queries)
        return outcome

    def _search_and_combine(
        self,
        aspect_queries: dict[str, str],
        search_func: Callable[[str], str],
        strategy: str,
    ) -> dict[str, Any]:
        """Run the aspect searches and return the combined text, raw results and errors."""
        results, errors = self._run_searches(aspect_queries, search_func)
        return {
            "combined_result": self._combine_results(results, strategy),
            "aspect_results": results,
            "errors": errors,
        }

    def _run_searches(
        self,
        aspect_queries: dict[str, str],
        search_func: Callable[[str], str],
    ) -> tuple[dict[str, str | None], list[str]]:
        """Report failures per aspect in request order, keeping query text out of logs."""
        def search(query: str) -> str:
            if not validate_query(query):
                raise ValueError("Invalid query")
            return search_func(query)

        tasks = _dispatch(search, list(aspect_queries.values()), self.max_workers, item_timeout=self.timeout)
        results: dict[str, str | None] = {}
        errors: list[str] = []
        for aspect, task in zip(aspect_queries, tasks, strict=True):
            if task is None:
                errors.append(f"Search timed out for aspect '{aspect}'")
                logger.warning("Aspect search timed out")
                results[aspect] = None
                continue
            try:
                results[aspect] = task.result()
            except Exception as exc:
                errors.append(f"Search failed for aspect '{aspect}': {sanitize_for_log_injection(str(exc))}")
                logger.error("Aspect search failed (%s)", type(exc).__name__)
                results[aspect] = None
        return results, errors

    def _combine_results(
        self,
        results: dict[str, str | None],
        strategy: str
    ) -> str:
        """
        Combine results from multiple aspects.

        Args:
            results: Dictionary of aspect -> result
            strategy: Combination strategy

        Returns:
            Combined result string
        """
        # Filter out None results
        valid_results = {k: v for k, v in results.items() if v is not None}

        if not valid_results:
            return "No results found for any aspect."

        if strategy == "concatenate":
            combined = []
            for aspect, result in valid_results.items():
                combined.append(f"=== {aspect.upper()} ===\n{result}\n")
            return "\n".join(combined)

        elif strategy == "summarize":
            # For summarize, just provide structured output
            combined = ["Combined results from multiple aspects:\n"]
            for aspect, result in valid_results.items():
                # Take first 500 chars of each result
                preview = result[:500] + "..." if len(result) > 500 else result
                combined.append(f"{aspect}: {preview}\n")
            return "\n".join(combined)

        else:
            return str(valid_results)

    def multi_aspect_search(
        self,
        query: str,
        search_func: Callable[[str], str],
        aspect_templates: dict[str, str] | None = None
    ) -> dict[str, Any]:
        """
        Convenience method for common multi-aspect searches.

        Args:
            query: Base search query
            search_func: Search function
            aspect_templates: Custom aspect query templates

        Returns:
            Combined search results
        """
        # Default aspect templates
        default_templates = {
            "overview": "{query} overview",
            "technical": "{query} technical details",
            "current": "{query} latest news",
            "comparison": "{query} comparison alternatives"
        }

        templates = aspect_templates or default_templates

        # Generate aspect queries
        aspect_queries = {
            aspect: template.format(query=query)
            for aspect, template in templates.items()
        }

        return self._search_and_combine(aspect_queries, search_func, "concatenate")


def parallel_map(
    func: Callable[[Any], Any],
    items: list[Any],
    max_workers: int = 4,
    timeout: int | None = None
) -> list[Any]:
    """
    Simple parallel map operation.

    Args:
        func: Function to apply to each item
        items: Items to process
        max_workers: Maximum parallel workers
        timeout: Optional timeout for the whole batch

    Returns:
        List of results
    """
    tasks = _dispatch(func, items, max_workers, batch_timeout=timeout)
    results = []
    for task in tasks:
        try:
            results.append(task.result() if task is not None else None)
        except Exception as exc:
            if not timeout:
                raise
            logger.error("Parallel map failed (%s)", type(exc).__name__)
            results.append(None)
    return results


def compare_entities_parallel(
    entities: list[str],
    search_func: Callable[[str], str],
    comparison_aspects: list[str],
    *,
    max_workers: int = 4,
) -> dict[str, Any]:
    """
    Compare multiple entities across different aspects in parallel.

    Args:
        entities: List of entities to compare (e.g., ["Python", "JavaScript"])
        search_func: Search function
        comparison_aspects: Aspects to compare (e.g., ["performance", "popularity"])
        max_workers: Maximum parallel comparisons

    Returns:
        Structured comparison results
    """
    logger.info(f"Comparing {len(entities)} entities across {len(comparison_aspects)} aspects")

    comparison_results = {}

    # For each aspect, search all entities in parallel
    for aspect in comparison_aspects:
        aspect_queries = [f"{entity} {aspect}" for entity in entities]

        results = parallel_map(search_func, aspect_queries, max_workers=max_workers)

        comparison_results[aspect] = {
            entity: result
            for entity, result in zip(entities, results, strict=True)
        }

    return {
        "entities": entities,
        "aspects": comparison_aspects,
        "comparisons": comparison_results
    }
