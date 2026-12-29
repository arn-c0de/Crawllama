"""Size unit conversions shared by the fetch and file-size limits."""

BYTES_PER_MB = 1024 * 1024


def mb_to_bytes(megabytes: float) -> float:
    """Convert megabytes to bytes (fractional limits such as 0.5 MB stay exact)."""
    return megabytes * BYTES_PER_MB


def bytes_to_mb(size_bytes: float) -> float:
    """Convert a byte count to megabytes."""
    return size_bytes / BYTES_PER_MB

BYTES_PER_GB = 1024 ** 3


def bytes_to_gb(size_bytes: float) -> float:
    """Convert a byte count to gigabytes."""
    return size_bytes / BYTES_PER_GB
