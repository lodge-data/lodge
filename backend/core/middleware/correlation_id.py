"""Correlation ID middleware.

Reads the `X-Correlation-Id` header on every incoming request (or mints
a fresh UUID4 if none is present), stores it in a contextvar for the
duration of the request, and echoes it on the response so clients can
correlate requests with server logs.

The contextvar is read by:

- `backend.core.observability.logging.JSONFormatter` — injects the ID
  as a top-level `correlation_id` field on every log line emitted
  during the request.
- `backend.core.observability.sentry` — attaches the ID as a tag on
  any Sentry events captured during the request.

Operators can grep a log aggregator for `correlation_id=<uuid>` to get
every log line that belongs to a single request, even across multiple
workers or modules.
"""

from __future__ import annotations

import uuid
from contextvars import ContextVar
from typing import Optional

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp

HEADER_NAME = "X-Correlation-Id"

# Module-level contextvar so the logging formatter can read the current
# request's correlation ID without needing a reference to the request.
_current_correlation_id: ContextVar[Optional[str]] = ContextVar(
    "lodge_correlation_id", default=None
)


def get_correlation_id() -> Optional[str]:
    """Return the correlation ID for the current request, or None if unset."""
    return _current_correlation_id.get()


def _new_id() -> str:
    return str(uuid.uuid4())


def _sanitize(header_value: Optional[str]) -> Optional[str]:
    """Accept only reasonably short, printable header values.

    Clients can pass their own correlation ID (useful for end-to-end
    traces that span multiple services) but we don't blindly trust it:
    too-long or non-printable values get replaced with a fresh UUID
    to avoid log injection or unbounded ID strings.
    """
    if header_value is None:
        return None
    value = header_value.strip()
    if not value:
        return None
    if len(value) > 128:
        return None
    if not value.isprintable():
        return None
    return value


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp) -> None:
        super().__init__(app)

    async def dispatch(self, request: Request, call_next):
        incoming = _sanitize(request.headers.get(HEADER_NAME))
        correlation_id = incoming or _new_id()

        token = _current_correlation_id.set(correlation_id)
        # Annotate the active OTel span (if any) with the
        # correlation id. OTel's FastAPI instrumentor wraps the
        # ASGI app OUTSIDE user middleware, so its own
        # ``server_request_hook`` fires BEFORE this middleware
        # and can't see the contextvar yet. Setting the
        # attribute from here means operators can pivot
        # log-line correlation_id ↔ trace in their observability
        # backend. Soft import — no dependency on OTel at
        # module load; no attribute set when OTel isn't wired.
        try:
            from opentelemetry import trace as _otel_trace

            span = _otel_trace.get_current_span()
            if span is not None and span.is_recording():
                span.set_attribute("lodge.correlation_id", correlation_id)
        except Exception:
            # Never let observability coupling break a request.
            pass

        try:
            response: Response = await call_next(request)
        finally:
            _current_correlation_id.reset(token)

        response.headers[HEADER_NAME] = correlation_id
        return response
