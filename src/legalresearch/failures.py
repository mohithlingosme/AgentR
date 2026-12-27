"""Classify handler exceptions as retryable or not before spending another attempt.

Retries are only useful for failures that may clear on their own: a timeout, a dropped
connection, a transient provider error. A malformed payload, a failed validation or a missing
permission will fail identically every time, so repeating it wastes attempts and hides the real
problem in a noisy retry loop.
"""
from __future__ import annotations

import sqlite3

from sqlalchemy.exc import IntegrityError as SAIntegrityError

from legalresearch.cancellation import RequestCancelled

RETRYABLE = "retryable"
NON_RETRYABLE = "non_retryable"

#: Programming or validation errors: the same input will fail the same way.
_NON_RETRYABLE_TYPES = (
    ValueError,
    TypeError,
    KeyError,
    LookupError,
    AttributeError,
    NotImplementedError,
    ImportError,
    AssertionError,
    NameError,
    UnboundLocalError,
    PermissionError,
    FileNotFoundError,
    IsADirectoryError,
    NotADirectoryError,
)


def classify_failure(exc: BaseException) -> dict[str, object]:
    """Return ``{"retryable": bool, "category": str, "exception": type name}``.

    The categories are deliberately coarse: callers act on ``retryable`` and store the label
    for diagnosis. Unknown exceptions stay retryable so an unexpected transient fault is still
    given its bounded attempts rather than dropped on the floor.
    """
    name = type(exc).__name__
    if isinstance(exc, RequestCancelled):
        return {"retryable": False, "category": "cancelled", "exception": name}
    if isinstance(exc, (sqlite3.IntegrityError, SAIntegrityError)):
        return {"retryable": False, "category": "conflict", "exception": name}
    if _is_client_http_error(exc):
        return {"retryable": False, "category": "http_client", "exception": name}
    if isinstance(exc, _NON_RETRYABLE_TYPES):
        category = "permission" if isinstance(exc, PermissionError) else (
            "configuration" if isinstance(exc, (FileNotFoundError, IsADirectoryError,
                                                NotADirectoryError)) else "invalid_input")
        return {"retryable": False, "category": category, "exception": name}
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return {"retryable": True, "category": "transient", "exception": name}
    if isinstance(exc, OSError):
        return {"retryable": True, "category": "io", "exception": name}
    return {"retryable": True, "category": "unknown", "exception": name}


def is_retryable(exc: BaseException) -> bool:
    return bool(classify_failure(exc)["retryable"])


def _is_client_http_error(exc: BaseException) -> bool:
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if not isinstance(status, int):
        return False
    if type(exc).__name__ != "HTTPError":
        return False
    # Timeouts and rate limits are the classic retryable 4xx responses; the rest are requests
    # the server will keep rejecting until the caller changes something.
    return 400 <= status < 500 and status not in (408, 425, 429)


__all__ = ["NON_RETRYABLE", "RETRYABLE", "classify_failure", "is_retryable"]
