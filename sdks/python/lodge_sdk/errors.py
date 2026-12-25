"""Public error type. Raised on any non-2xx response from the
Lodge API. Callers ``except ApiError`` to distinguish HTTP
failures from network / programmer errors.

``status`` is the HTTP status and ``code`` is the server's machine-readable
error code when the response carries one (``detail.code``, for example
``summary_projection_warming``), so callers branch on them rather than on
message text. ``retry_after`` is the server's retry hint in seconds (the
``Retry-After`` header, else ``detail.retry_after_seconds``) when it sent one.

The ``body`` attribute carries whatever the server returned --
usually a ``{"detail": str}`` for FastAPI errors, sometimes a
richer structure (onboarding's per-step report, drift
buckets, etc.). Consumers narrow with their own type checks.
"""

from __future__ import annotations

from typing import Any, Optional


class ApiError(Exception):
    """HTTP error raised by :meth:`LodgeClient.request`."""

    def __init__(
        self,
        status: int,
        message: str,
        body: Any,
        retry_after_header: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.body = body
        detail = body.get("detail") if isinstance(body, dict) else None
        structured = detail if isinstance(detail, dict) else {}
        code = structured.get("code")
        self.code: Optional[str] = code if isinstance(code, str) else None
        self.retry_after: Optional[float] = _retry_after(retry_after_header, structured)

    def __repr__(self) -> str:
        return f"ApiError(status={self.status}, code={self.code!r}, message={self.args[0]!r})"


def _retry_after(header: Optional[str], structured: dict[str, Any]) -> Optional[float]:
    if header is not None:
        try:
            seconds = float(header)
        except ValueError:
            seconds = None
        else:
            return seconds if seconds >= 0 else None
    hint = structured.get("retry_after_seconds")
    if isinstance(hint, (int, float)) and not isinstance(hint, bool) and hint >= 0:
        return float(hint)
    return None


__all__ = ["ApiError"]
