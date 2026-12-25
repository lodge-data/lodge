"""Tell a passing storage or database outage apart from a real run failure.

A long attempt, such as copying a full-length video into the malware scanner,
spends minutes on the network. One stalled socket in that window should not
end the run when its inputs are still durable: a connection-level failure is
worth another attempt within the run kind's attempt cap and deadline.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from azure.core.exceptions import (
    HttpResponseError,
    IncompleteReadError,
    ServiceRequestError,
    ServiceResponseError,
)
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from backend.core.db.lock_contention import error_chain

#: Responses a storage service sends while it is overloaded or restarting.
_TRANSIENT_HTTP_STATUSES = frozenset({408, 429, 500, 502, 503, 504})
_TRANSIENT_TYPES = (
    TimeoutError,
    ConnectionError,
    ServiceRequestError,
    ServiceResponseError,
    IncompleteReadError,
    OperationalError,
    PoolTimeoutError,
)
_MESSAGE_LIMIT = 500
#: SDK messages can quote request URLs, and a signed one carries its
#: credential in the query string.
_URL_QUERY = re.compile(r"(https?://[^\s?'\"]+)\?[^\s'\"]*")


def _transient_link(error: BaseException) -> bool:
    if isinstance(error, HttpResponseError) and not isinstance(error, _TRANSIENT_TYPES):
        return error.status_code in _TRANSIENT_HTTP_STATUSES
    return isinstance(error, _TRANSIENT_TYPES)


def is_transient_failure(
    error: BaseException, *, final: tuple[type[BaseException], ...] = ()
) -> bool:
    """True when the error, or anything that caused it, is a connection-level failure.

    Storage wrappers re-raise SDK errors as their own types (an Azure read
    timeout surfaces as ``ObjectStorageError``), so the whole cause chain is
    inspected. ``final`` names outcomes another attempt cannot change, such
    as cancellation or a refusal, even when a timeout led to them.
    """

    if isinstance(error, (PermissionError, *final)):
        return False
    return any(_transient_link(link) for link in error_chain(error))


def failure_record(error: BaseException, *, attempt: int | None = None) -> dict[str, Any]:
    """A durable, bounded description of one failure, for operators.

    Worker logs do not survive a redeploy, so the run row keeps what went
    wrong. Causes are recorded by type only, URL query strings are removed
    from the message, and a SQLAlchemy message stops before its statement and
    bound parameters, so no signed credential or row value is persisted.
    """

    causes = list(error_chain(error))[1:]
    message = str(error).split("\n[SQL:", 1)[0]
    return {
        "at": datetime.now(timezone.utc).isoformat(),
        "attempt": attempt,
        "type": type(error).__name__,
        "message": _URL_QUERY.sub(r"\1?<redacted>", message)[:_MESSAGE_LIMIT],
        "causes": [f"{type(link).__module__}.{type(link).__name__}" for link in causes],
    }


__all__ = ["failure_record", "is_transient_failure"]
