"""One-based references into previously stored search results."""

from collections.abc import Sequence
from typing import Any, TypeGuard

_NO_RESULTS = "No previous search results available. Please perform a search first."


SOURCE_FIELDS = ("url", "title", "snippet")


def valid_source_fields(row: object) -> TypeGuard[dict[str, Any]]:
    """Legacy rows can omit display fields, but supplied values must be text."""
    return isinstance(row, dict) and all(isinstance(row.get(key, ""), str) for key in SOURCE_FIELDS)


def _number_error(number: object, count: int) -> str | None:
    if isinstance(number, bool) or not isinstance(number, int):
        return f"{number} (not integer)"
    if number < 1:
        return f"{number} (< 1)"
    if number > count:
        return f"{number} (> {count})"
    return None


def validate_result_numbers(numbers: Sequence[int], count: int) -> tuple[list[int], str | None]:
    """Accept the entire selection in order or report all invalid references."""
    if not count:
        return [], _NO_RESULTS
    invalid = [error for num in numbers if (error := _number_error(num, count))]
    if invalid:
        return [], f"Invalid results: {invalid}. Available results: 1-{count}."
    if not numbers:
        return [], f"No valid results found. Available results: 1-{count}."
    return list(numbers), None


def get_result(results: Sequence[object], number: int) -> dict[str, Any] | None:
    """Look up a one-based reference without allowing negative indexing."""
    if _number_error(number, len(results)):
        return None
    result = results[number - 1]
    return result if isinstance(result, dict) else None


def result_url(result: dict[str, Any]) -> str | None:
    """Return a nonempty address for the page reader to validate and fetch."""
    url = result.get("url")
    return (url.strip() or None) if isinstance(url, str) else None


def comparison_targets(
    results: Sequence[object], numbers: Sequence[int]
) -> tuple[list[dict[str, Any]], str | None]:
    """Resolve the first two references before either page is loaded."""
    if len(numbers) < 2:
        return [], (
            "Please provide at least two result numbers "
            "(e.g. 'Connection between result 1 and result 2')."
        )
    if not results:
        return [], _NO_RESULTS

    targets = []
    for num in numbers[:2]:
        result = get_result(results, num)
        if result is None:
            return [], f"Result {num} does not exist (available: 1-{len(results)})."
        url = result_url(result)
        if url is None:
            return [], f"Error accessing result #{num}."
        targets.append({"url": url, "title": result.get("title", ""), "number": num})
    return targets, None
