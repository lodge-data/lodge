"""One HTTP request to a fixed provider API, with write-path error semantics.

Writers call fixed provider origins (``slack.com``, ``app.asana.com``,
``sheets.googleapis.com``), never user-supplied URLs, so requests go out
directly with redirects disabled. A request that did not complete raises a
:class:`ConnectorWriteError` without the exception text, which can echo
headers; the receipt path retries it with the same request id.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Callable
from urllib.request import getproxies

import httpx

from backend.core.connectors.sources.errors import parse_retry_after
from backend.core.connectors.writers import ConnectorWriteError

TIMEOUT_SECONDS = 30.0
#: How long an idle provider connection is kept for the next request.
KEEPALIVE_SECONDS = 30.0


class _KeptTransport(httpx.BaseTransport):
    """Provider connections shared by every request, so one write pays one handshake.

    Only the connections are shared. Each request still has its own client, so
    no cookie or header of one account's request can reach another's.
    """

    def __init__(self) -> None:
        self._transport = httpx.HTTPTransport(
            limits=httpx.Limits(
                max_connections=100,
                max_keepalive_connections=20,
                keepalive_expiry=KEEPALIVE_SECONDS,
            )
        )

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        return self._transport.handle_request(request)

    def close(self) -> None:
        """A client closes its transport when its request ends; these connections stay."""


@lru_cache(maxsize=1)
def _kept_transport() -> _KeptTransport | None:
    # Built on first use, never at import: a worker forks after importing this.
    # A client given a transport ignores HTTPS_PROXY, so behind an egress proxy
    # each request keeps httpx's own.
    return None if getproxies() else _KeptTransport()


@dataclass(frozen=True)
class ProviderResponse:
    status_code: int
    headers: httpx.Headers
    payload: Any
    text: str

    def references(self, header_names: tuple[str, ...]) -> dict[str, str]:
        """The provider's support references present on this response, by header name."""
        return {name: self.headers[name] for name in header_names if self.headers.get(name)}

    def diagnostic_body(self) -> Any:
        """The full response body for the receipt: parsed JSON, else the raw text."""
        return self.payload if self.payload is not None else {"body": self.text}


def provider_request(
    provider: str,
    method: str,
    url: str,
    *,
    token: str,
    json_body: Any = None,
    params: dict[str, Any] | None = None,
    before_send: Callable[[], None] | None = None,
) -> ProviderResponse:
    """Send one request; call ``before_send`` immediately before it goes out."""
    if before_send is not None:
        before_send()
    try:
        with httpx.Client(
            transport=_kept_transport(), timeout=TIMEOUT_SECONDS, follow_redirects=False
        ) as client:
            response = client.request(
                method,
                url,
                params=params,
                json=json_body,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
    except httpx.RequestError as exc:
        raise ConnectorWriteError(
            f"The {provider} request did not complete ({type(exc).__name__}); "
            "retry with the same request."
        ) from exc
    try:
        payload = response.json() if response.content else None
    except ValueError:
        payload = None
    return ProviderResponse(
        status_code=response.status_code,
        headers=response.headers,
        payload=payload,
        text=response.text,
    )


def provider_error(
    provider: str,
    response: ProviderResponse,
    message: str,
    *,
    references: dict[str, Any],
) -> ConnectorWriteError:
    """A write failure carrying the full response and the provider's support references.

    A rate-limited response names how long the provider asked Lodge to wait;
    the caller retries later with the same request, never inside ``write``.
    """
    details = dict(references)
    if response.status_code == 429:
        wait = parse_retry_after(response.headers)
        details["retry_after_seconds"] = wait
        message = (
            f"{provider} is rate limiting this connection; retry after {math.ceil(wait)} seconds."
            if wait is not None
            else f"{provider} is rate limiting this connection; retry later."
        )
    return ConnectorWriteError(
        message,
        status_code=response.status_code,
        response=response.diagnostic_body(),
        provider_details=details,
    )
