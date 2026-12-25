"""Connector sync retry and error-classification helpers."""

CONNECTOR_TRANSIENT_JOB_RETRY_BASE_DELAY_SECONDS = 30.0
CONNECTOR_TRANSIENT_JOB_RETRY_MAX_DELAY_SECONDS = 300.0


def connector_error_from_sync_result(sync_result):
    """The connection problem a sync that read nothing and failed every item shows.

    Each failure is about one item (a file, a record), so none of them alone
    stops the connection: the error is never terminal here. A source that
    cannot read the connection at all raises instead, and that error is
    classified by the source. Syncs that keep failing every item still stop
    the connection through the consecutive-failure limit.
    """
    if sync_result.failed == 0 or sync_result.processed > 0:
        return None

    from backend.core.connectors.sources.errors import ConnectorError, ConnectorErrorKind

    message = "\n".join(sync_result.errors) if sync_result.errors else "Connector sync failed"
    if "HTTP 403" in message:
        kind = ConnectorErrorKind.PERMISSION_DRIFT
    elif "HTTP 404" in message:
        kind = ConnectorErrorKind.CONFIG_INVALID
    elif "HTTP 429" in message:
        kind = ConnectorErrorKind.RATE_LIMITED
    elif any(f"HTTP {status}" in message for status in range(500, 600)):
        kind = ConnectorErrorKind.UPSTREAM_5XX
    else:
        kind = ConnectorErrorKind.UNKNOWN
    return ConnectorError.from_kind(kind, message=message, is_terminal=False)


def connector_job_retry_delay_seconds(
    *,
    retry_attempt: int,
    retry_after: float | None,
) -> float:
    if retry_after is not None and retry_after > 0:
        return min(retry_after, CONNECTOR_TRANSIENT_JOB_RETRY_MAX_DELAY_SECONDS)
    delay = CONNECTOR_TRANSIENT_JOB_RETRY_BASE_DELAY_SECONDS * (2 ** max(0, retry_attempt - 1))
    return min(delay, CONNECTOR_TRANSIENT_JOB_RETRY_MAX_DELAY_SECONDS)
