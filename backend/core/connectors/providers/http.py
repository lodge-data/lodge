"""One provider HTTP request with complete diagnostics on refusal.

Providers differ in how they describe a failure and which header carries
their support reference; everything else (no redirects, bounded time, rate
limit waits, classification for the connector error taxonomy) is shared.
"""

from __future__ import annotations

import logging
import math
import time
from typing import Any, Callable

import httpx

from backend.core.connectors.sources.errors import (
    ConnectorError,
    ConnectorErrorKind,
    parse_retry_after,
)
from backend.core.connectors.writers import ConnectorWriteError

logger = logging.getLogger(__name__)

MAX_RESPONSE_BYTES = 256 * 1024 * 1024


class ProviderError(RuntimeError):
    """A provider refused or did not answer a request."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        response: Any = None,
        request_id: str | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.response = response
        self.request_id = request_id
        self.retry_after = retry_after

    # The provider's name for its support reference, kept on write receipts.
    request_id_name = "request_id"

    def provider_details(self) -> dict[str, Any]:
        return {self.request_id_name: self.request_id}

    def write_error(self) -> ConnectorWriteError:
        return ConnectorWriteError(
            str(self),
            status_code=self.status_code,
            response=self.response,
            provider_details=self.provider_details(),
        )

    def explained(self, fixes: dict[int, str]) -> str:
        """The refusal with the plain-language fix for its status, when one is known."""
        fix = fixes.get(self.status_code or 0)
        return f"{fix} ({self})" if fix else str(self)

    def connector_error(self) -> ConnectorError:
        status = self.status_code
        kind = ConnectorErrorKind.UNKNOWN
        if status == 401:
            kind = ConnectorErrorKind.AUTH_REVOKED
        elif status == 403:
            kind = ConnectorErrorKind.PERMISSION_DRIFT
        elif status == 429:
            kind = ConnectorErrorKind.RATE_LIMITED
        elif status is not None and status >= 500:
            kind = ConnectorErrorKind.UPSTREAM_5XX
        elif status in (400, 404, 409, 422):
            kind = ConnectorErrorKind.CONFIG_INVALID
        elif status is None:
            kind = ConnectorErrorKind.NETWORK
        return ConnectorError.from_kind(kind, message=str(self), retry_after=self.retry_after)


def reset_wait(headers: httpx.Headers, name: str) -> float | None:
    """Seconds until an epoch-seconds rate limit reset header, if present."""
    raw = headers.get(name)
    try:
        reset = float(raw) if raw is not None else math.nan
    except ValueError:
        return None
    if not math.isfinite(reset):
        return None
    return max(0.0, min(reset - time.time(), 3600.0))


def send(
    method: str,
    url: str,
    *,
    error_type: type[ProviderError],
    provider: str,
    describe: Callable[[Any], str],
    request_id_header: str | None,
    reset_header: str | None = None,
    headers: dict[str, str] | None = None,
    auth: httpx.Auth | None = None,
    params: dict[str, Any] | None = None,
    json: Any = None,
    timeout: float = 60.0,
    ok_statuses: tuple[int, ...] = (),
) -> httpx.Response:
    """Send once; raise ``error_type`` with the provider's full response on refusal."""
    try:
        with httpx.Client(timeout=timeout, follow_redirects=False, auth=auth) as client:
            response = client.request(method, url, params=params, json=json, headers=headers)
    except httpx.RequestError as exc:
        raise error_type(
            f"{provider} did not answer the request; it can be retried safely."
        ) from exc
    request_id = response.headers.get(request_id_header) if request_id_header else None
    logger.info(
        "%s response method=%s status=%s request_id=%s",
        provider,
        method,
        response.status_code,
        request_id,
    )
    if len(response.content) > MAX_RESPONSE_BYTES:
        raise error_type(
            f"{provider} returned more than 256 MiB in one response; nothing was stored.",
            status_code=response.status_code,
            request_id=request_id,
        )
    if response.status_code < 300 or response.status_code in ok_statuses:
        return response
    try:
        body: Any = response.json()
    except ValueError:
        body = {"body": response.text}
    retry_after = parse_retry_after(response.headers)
    if retry_after is None and reset_header and response.status_code == 429:
        retry_after = reset_wait(response.headers, reset_header)
    message = f"{provider} rejected the request (HTTP {response.status_code})."
    detail = describe(body)
    if detail:
        message += f" {detail}"
    if request_id:
        message += f" Support reference: {request_id}."
    raise error_type(
        message,
        status_code=response.status_code,
        response=body,
        request_id=request_id,
        retry_after=retry_after,
    )


def json_body(response: httpx.Response, error_type: type[ProviderError], provider: str) -> Any:
    try:
        return response.json()
    except ValueError as exc:
        raise error_type(
            f"{provider} returned a response that is not JSON.",
            status_code=response.status_code,
            response={"body": response.text},
        ) from exc
