"""Error classification for college sports data connectors."""

from __future__ import annotations

import httpx

from backend.core.connectors.sources.college_sports_data.contracts import (
    CollegeSportsDataConfigError,
)
from backend.core.connectors.sources.errors import (
    ConnectorError,
    ConnectorErrorKind,
    classify_common_errors,
    classify_http_status_error,
    truncate_error_message,
)


def categorize_college_sports_error(exc: BaseException) -> ConnectorError:
    common = classify_common_errors(exc)
    if common is not None:
        return common
    if isinstance(exc, CollegeSportsDataConfigError):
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
