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
from typing import Any, Callable

import httpx

from backend.core.connectors.sources.errors import parse_retry_after
from backend.core.connectors.writers import ConnectorWriteError

TIMEOUT_SECONDS = 30.0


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
        with httpx.Client(timeout=TIMEOUT_SECONDS, follow_redirects=False) as client:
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
