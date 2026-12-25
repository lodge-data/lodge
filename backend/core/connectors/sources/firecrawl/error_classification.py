"""Firecrawl-specific connector error classification."""

from __future__ import annotations

import httpx

from backend.core.connectors.sources.errors import (
    MAX_ERROR_MESSAGE_LEN,
    ConnectorError,
    ConnectorErrorKind,
    classify_common_errors,
    classify_http_status_error,
    redact_secrets,
    truncate_error_message,
)
from backend.core.connectors.sources.firecrawl.config import FirecrawlConfigError


def classify_firecrawl_error(
    exc: BaseException,
    *,
    base_url: str,
    timeout_seconds: int,
    max_timeout_seconds: int,
) -> ConnectorError:
    """Classify one Firecrawl failure with actionable reachability detail."""

    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
        return _network_error(
            f"Could not open a connection to Firecrawl at {base_url} "
            f"within {timeout_seconds}s. Confirm the service is running "
            "and that this host is allowed to reach that address."
        )
    if isinstance(exc, (httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout)):
        return _network_error(
            f"Firecrawl at {base_url} accepted the connection but did "
            f"not answer within {timeout_seconds}s. A cold browser "
            "start can exceed that; raise config.request_timeout_seconds "
            f"(maximum {max_timeout_seconds})."
        )

    common = classify_common_errors(exc)
    if common is not None:
        return common
    if isinstance(exc, FirecrawlConfigError):
        return ConnectorError.from_kind(
            ConnectorErrorKind.CONFIG_INVALID,
            message=truncate_error_message(exc),
        )
    if isinstance(exc, httpx.HTTPStatusError):
        return classify_http_status_error(
            exc,
            status_400=ConnectorErrorKind.CONFIG_INVALID,
            status_401=ConnectorErrorKind.AUTH_REVOKED,
            status_403=ConnectorErrorKind.AUTH_REVOKED,
            status_404=ConnectorErrorKind.CONFIG_INVALID,
            extra_4xx_overrides={422: ConnectorErrorKind.CONFIG_INVALID},
        )
    if isinstance(exc, httpx.HTTPError):
        return ConnectorError.from_kind(
            ConnectorErrorKind.NETWORK,
            message=truncate_error_message(exc),
        )
    return ConnectorError.from_kind(
        ConnectorErrorKind.UNKNOWN,
        message=truncate_error_message(exc),
    )


def _network_error(message: str) -> ConnectorError:
    # base_url can contain userinfo, so redact before the result reaches logs.
    return ConnectorError.from_kind(
        ConnectorErrorKind.NETWORK,
        message=redact_secrets(message)[:MAX_ERROR_MESSAGE_LEN],
    )


__all__ = ["classify_firecrawl_error"]
