"""Shared types for outbound webhook delivery."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Protocol

MAX_SEND_ATTEMPTS = 8

# 4xx status codes that SHOULD trigger a retry (not a terminal
# client error). 408 = Request Timeout, 429 = Too Many Requests.
# Everything else in 4xx = the recipient rejected our payload
# shape — retrying won't change the outcome.
_RETRYABLE_4XX = frozenset({408, 429})

# A receiver's error body is only ever stored as a short last_error string,
# so 1 MiB is far more than any useful message and small enough that a
# compressed bomb from a hostile receiver cannot exhaust memory.
WEBHOOK_ERROR_BODY_MAX_BYTES = 1024 * 1024


class HttpPoster(Protocol):
    """Injectable HTTP client. Real code uses :class:`HttpxPoster`;
    tests inject a fake that records the call + returns a fixed
    status. Mirrors the Slack dispatcher pattern so the
    delivery path never hits the network in tests.

    ``raw_body`` is the exact bytes that will travel on the wire.
    The dispatcher signs ``raw_body`` and passes those same bytes
    here so that a receiver computing HMAC over the request body
    matches the ``X-Lodge-Signature`` header. Callers MUST NOT
    re-serialize; ``json_body`` is passed alongside only so test
    fakes can assert against the parsed dict.
    """

    def post(
        self,
        url: str,
        *,
        raw_body: bytes,
        json_body: dict[str, Any],
        headers: dict[str, str],
        timeout_seconds: float,
    ) -> "PostResult": ...


@dataclass(frozen=True)
class PostResult:
    """Outcome of one HTTP attempt. ``status_code`` is ``None`` for
    transport-level failures (DNS, connect, timeout) where we
    never got a response line. ``error`` is the full response body
    on HTTP failure or a sanitized exception class name for transport
    failure; NULL on 2xx."""

    status_code: Optional[int]
    error: Optional[str] = None


class HttpxPoster:
    """Default real poster. Lazy-imports httpx so test suites that
    never hit the network don't pay the import cost."""

    def post(
        self,
        url: str,
        *,
        raw_body: bytes,
        json_body: dict[str, Any],
        headers: dict[str, str],
        timeout_seconds: float,
    ) -> PostResult:
        try:
            import httpx
            from lodge_egress import GuardedTransport

            from backend.core.io.http_body import bounded_error_text, bounded_request_headers
        except ImportError:
            return PostResult(
                status_code=None,
                error="httpx not installed — webhook delivery disabled",
            )
        try:
            # Send ``raw_body`` via ``content=`` so httpx does NOT
            # re-serialize — the bytes that hit the wire are
            # byte-identical to what we signed. Using ``json=`` would
            # re-encode the dict with httpx's separators (``", "``
            # vs canonical ``","``) and break signature verification
            # on the receiver side.
            # GuardedTransport enforces connect-time IP checks so DNS
            # rebinding between validation and dial cannot reach private hosts.
            with httpx.Client(
                transport=GuardedTransport(),
                timeout=timeout_seconds,
                follow_redirects=False,
                trust_env=False,
            ) as client:
                with client.stream(
                    "POST",
                    url,
                    content=raw_body,
                    headers=bounded_request_headers(headers),
                ) as resp:
                    if 200 <= resp.status_code < 300:
                        # The body is never read, so it is never decoded.
                        return PostResult(status_code=resp.status_code)
                    return PostResult(
                        status_code=resp.status_code,
                        error=bounded_error_text(
                            resp, WEBHOOK_ERROR_BODY_MAX_BYTES, sender="receiver"
                        ),
                    )
        except Exception as e:
            # Transport failure (DNS, timeout, connection refused).
            # Use the exception class name rather than str(e) so a
            # stray exception message can't leak auth tokens from
            # a misconfigured URL.
            return PostResult(status_code=None, error=type(e).__name__)


@dataclass
class DispatchResult:
    """Summary a scheduler tick returns to its caller for logging
    + metrics. ``considered`` is events scanned; ``attempted`` is
    (event, sub) pairs; ``sent`` is terminal successes in this
    tick."""

    considered: int = 0
    attempted: int = 0
    sent: int = 0
    permanent_failures: int = 0
    transient_failures: int = 0
    poisoned: int = 0


__all__ = [
    "DispatchResult",
    "HttpPoster",
    "HttpxPoster",
    "MAX_SEND_ATTEMPTS",
    "PostResult",
    "WEBHOOK_ERROR_BODY_MAX_BYTES",
    "_RETRYABLE_4XX",
]
