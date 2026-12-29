"""Structural checks shared by stored memory and JSON imports."""
from .constants import CATEGORIES


def entry_key(category: str) -> str:
    return "text" if category == "notes" else "value"


def validate_memory_data(data: object) -> dict:
    """Check all supplied categories before publishing or merging any rows."""
    if not isinstance(data, dict) or not any(key in data for key in CATEGORIES):
        raise ValueError("Expected a memory export containing at least one category")
    for category in CATEGORIES:
        if category not in data:
            continue
        items = data[category]
        if not isinstance(items, list):
            raise ValueError(f"Expected a list for {category}")
        key = entry_key(category)
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("metadata", {}), dict):
                raise ValueError(f"Invalid entry in {category}")
            if not isinstance(item.get(key), str) or not item[key].strip():
                raise ValueError(f"Invalid {key} in {category}")
    return data
