"""Shared endpoint error handling: one place that turns failures into HTTP errors."""
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TypeVar

from fastapi import HTTPException, status

from utils.redis_utils import SecurityStoreUnavailable

logger = logging.getLogger("crawllama")


@contextmanager
def http_errors(
    detail: str,
    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR,
    *,
    invalid_request: str | None = None,
) -> Iterator[None]:
    """Run an endpoint body and map unexpected exceptions to an ``HTTPException``.

    - ``HTTPException`` raised inside passes through unchanged.
    - With ``invalid_request`` set, a ``ValueError`` becomes a 400 with that
      detail and is logged as a warning (rejected input, not a server fault).
    - Any other exception is logged and re-raised as ``status_code`` with
      ``detail``.

    SECURITY: the client only ever sees the fixed ``detail`` text; exception
    types identify failures in logs without exposing exception arguments.
    """
    try:
        yield
    except (HTTPException, SecurityStoreUnavailable):
        raise
    except ValueError as e:
        if invalid_request is None:
            logger.error("%s (%s)", detail, type(e).__name__)
            raise HTTPException(status_code=status_code, detail=detail) from e
        logger.warning("%s (%s)", invalid_request, type(e).__name__)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=invalid_request) from e
    except Exception as e:
        logger.error("%s (%s)", detail, type(e).__name__)
        raise HTTPException(status_code=status_code, detail=detail) from e


T = TypeVar("T")


def require_available(component: T | None, detail: str) -> T:
    """Return ``component`` or raise a 503 with ``detail`` when it is not set up."""
    if not component:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=detail)
    return component
