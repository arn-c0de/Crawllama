"""Shared endpoint error handling: one place that turns failures into HTTP errors."""
import logging
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import HTTPException, status

from utils.redis_utils import SecurityStoreUnavailable
from utils.validators import sanitize_exception_message

logger = logging.getLogger("crawllama")


@contextmanager
def http_errors(
    detail: str,
    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR,
    *,
    invalid_request: str | None = None,
    exc_info: bool = True,
) -> Iterator[None]:
    """Run an endpoint body and map unexpected exceptions to an ``HTTPException``.

    - ``HTTPException`` raised inside passes through unchanged.
    - With ``invalid_request`` set, a ``ValueError`` becomes a 400 with that
      detail and is logged as a warning (rejected input, not a server fault).
    - Any other exception is logged and re-raised as ``status_code`` with
      ``detail``.

    SECURITY: the client only ever sees the fixed ``detail`` text; exception
    text goes to the log, sanitized.
    """
    try:
        yield
    except (HTTPException, SecurityStoreUnavailable):
        raise
    except ValueError as e:
        if invalid_request is None:
            _log_failure(detail, e, exc_info)
            raise HTTPException(status_code=status_code, detail=detail) from e
        logger.warning("%s: %s", invalid_request, sanitize_exception_message(str(e)))
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=invalid_request) from e
    except Exception as e:
        _log_failure(detail, e, exc_info)
        raise HTTPException(status_code=status_code, detail=detail) from e


def _log_failure(detail: str, exc: Exception, exc_info: bool) -> None:
    logger.error("%s: %s", detail, sanitize_exception_message(str(exc)), exc_info=exc_info)
