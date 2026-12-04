"""Parallel search utilities for multi-aspect information gathering."""
import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed, wait
from concurrent.futures import TimeoutError as FuturesTimeoutError
from typing import Any

from utils.validators import sanitize_for_log_injection, validate_query

logger = logging.getLogger("crawllama")


class ParallelSearchManager:
    """Manager for parallel search operations across multiple aspects."""

    def __init__(self, max_workers: int = 4, timeout: int = 30):
        """
        Initialize parallel search manager.

        Args:
            max_workers: Maximum number of parallel workers
            timeout: Timeout per search task in seconds
        """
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
        start_time = time.time()

        if not validate_query(base_query):
            raise ValueError("Invalid base query")

        # Create aspect-specific queries
        aspect_queries = {
            aspect: f"{base_query} {aspect}"
            for aspect in aspects
        }

        results, errors = self._run_searches(aspect_queries, search_func)

        # Combine results
        combined = self._combine_results(results, combine_strategy)

        elapsed = time.time() - start_time
        logger.info(f"Parallel search completed in {elapsed:.2f}s")

        return {
            "combined_result": combined,
            "aspect_results": results,
            "errors": errors,
            "elapsed_time": elapsed,
            "aspects_completed": len([r for r in results.values() if r is not None]),
            "total_aspects": len(aspects)
        }

    def _safe_search(
        self,
        search_func: Callable[[str], str],
        query: str,
        aspect: str
    ) -> str:
        """
        Safely execute search with error handling.

        Args:
            search_func: Search function to execute
            query: Search query
            aspect: Aspect being searched

        Returns:
            Search result
        """
        if not validate_query(query):
            raise ValueError("Invalid query")

        safe_query = sanitize_for_log_injection(query)
        logger.debug(f"Executing search for aspect '{aspect}': {safe_query}")
        return search_func(query)

    def _run_searches(
        self,
        aspect_queries: dict[str, str],
        search_func: Callable[[str], str],
    ) -> tuple[dict[str, str | None], list[str]]:
        """Collect completed searches and report failures and timeouts per aspect."""
        results: dict[str, str | None] = {}
        errors: list[str] = []
        executor = ThreadPoolExecutor(max_workers=self.max_workers)
        timed_out = False
        try:
            future_to_aspect = {
                executor.submit(self._safe_search, search_func, query, aspect): aspect
                for aspect, query in aspect_queries.items()
            }
            try:
                for future in as_completed(
                    future_to_aspect, timeout=self.timeout * len(aspect_queries)
                ):
                    aspect = future_to_aspect[future]
                    try:
                        results[aspect] = future.result()
                        logger.info("Completed search for aspect: %s", aspect)
                    except Exception as exc:
                        safe_error = sanitize_for_log_injection(str(exc))
                        error_msg = f"Search failed for aspect '{aspect}': {safe_error}"
                        logger.error(error_msg)
                        errors.append(error_msg)
                        results[aspect] = None
            except FuturesTimeoutError:
                timed_out = True
                for future, aspect in future_to_aspect.items():
                    if aspect not in results:
                        future.cancel()
                        error_msg = f"Search timed out for aspect '{aspect}'"
                        logger.error(error_msg)
                        errors.append(error_msg)
                        results[aspect] = None
        finally:
            executor.shutdown(wait=not timed_out, cancel_futures=timed_out)
        # Requested aspect order, not completion order (stable combined text)
        return {aspect: results.get(aspect) for aspect in aspect_queries}, errors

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

        results, errors = self._run_searches(aspect_queries, search_func)

        combined = self._combine_results(results, "concatenate")

        return {
            "combined_result": combined,
            "aspect_results": results,
            "errors": errors
        }


class BatchProcessor:
    """Process multiple items in parallel batches."""

    def __init__(self, max_workers: int = 4, batch_size: int = 10):
        """
        Initialize batch processor.

        Args:
            max_workers: Maximum parallel workers
            batch_size: Items per batch
        """
        self.max_workers = max_workers
        self.batch_size = batch_size

    def process_batch(
        self,
        items: list[Any],
        process_func: Callable[[Any], Any],
        show_progress: bool = True
    ) -> list[Any]:
        """
        Process items in parallel batches.

        Args:
            items: Items to process
            process_func: Function to process each item
            show_progress: Log progress

        Returns:
            List of processed results
        """
        total_items = len(items)
        logger.info(f"Processing {total_items} items in batches")

        results = []
        processed = 0

        # Process in batches
        for i in range(0, total_items, self.batch_size):
            batch = items[i:i + self.batch_size]

            with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
                batch_results = list(executor.map(process_func, batch))

            results.extend(batch_results)
            processed += len(batch)

            if show_progress:
                logger.info(f"Batch progress: {processed}/{total_items} items")

        logger.info(f"Batch processing complete: {len(results)} results")
        return results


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
    if not timeout:  # None or 0: no timeout, as before
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            return list(executor.map(func, items))

    executor = ThreadPoolExecutor(max_workers=max_workers)
    try:
        futures = [executor.submit(func, item) for item in items]
        done, _ = wait(futures, timeout=timeout)
        results = []
        for future in futures:
            try:
                results.append(future.result() if future in done else None)
            except Exception as e:
                logger.error(f"Parallel map error: {e}")
                results.append(None)
        return results
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def compare_entities_parallel(
    entities: list[str],
    search_func: Callable[[str], str],
    comparison_aspects: list[str]
) -> dict[str, Any]:
    """
    Compare multiple entities across different aspects in parallel.

    Args:
        entities: List of entities to compare (e.g., ["Python", "JavaScript"])
        search_func: Search function
        comparison_aspects: Aspects to compare (e.g., ["performance", "popularity"])

    Returns:
        Structured comparison results
    """
    logger.info(f"Comparing {len(entities)} entities across {len(comparison_aspects)} aspects")

    comparison_results = {}

    # For each aspect, search all entities in parallel
    for aspect in comparison_aspects:
        aspect_queries = [f"{entity} {aspect}" for entity in entities]

        with ThreadPoolExecutor(max_workers=len(entities)) as executor:
            results = list(executor.map(search_func, aspect_queries))

        comparison_results[aspect] = {
            entity: result
            for entity, result in zip(entities, results, strict=False)
        }

    return {
        "entities": entities,
        "aspects": comparison_aspects,
        "comparisons": comparison_results
    }
