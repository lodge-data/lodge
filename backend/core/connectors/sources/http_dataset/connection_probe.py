"""The one-request reachability and sign-in probe behind ``check_connection``."""

from __future__ import annotations

from typing import Callable

import httpx

from backend.core.connectors.sources.http_dataset.auth import DatasetAuth
from backend.core.connectors.sources.http_dataset.refusal import BODY_LIMIT, refusal_error
from backend.core.connectors.sources.http_dataset.transport import fetch_browser_compatible
from backend.core.io.http_body import bounded_request_headers, iter_bounded_body

PROBE_TIMEOUT_SECONDS = 30.0


def probe_dataset(
    probe_url: str,
    *,
    auth: DatasetAuth,
    browser_compatible: bool,
    timeout: float,
    max_download_bytes: int,
    validate_url: Callable[[str], str],
) -> None:
    """Request the first byte of ``probe_url`` with the connection's sign-in.

    Raises the transport's own error (``httpx.HTTPStatusError`` for a refused
    request) so the caller can classify it; returns quietly when the host
    answers.
    """
    timeout = min(timeout, PROBE_TIMEOUT_SECONDS)
    if browser_compatible:
        fetch_browser_compatible(
            probe_url,
            timeout=timeout,
            max_download_bytes=max_download_bytes,
            validate_url=validate_url,
            collect_body=False,
            auth=auth,
        )
        return
    # Streamed so nothing past the status is read for an answered probe (a host
    # may ignore the Range header and send the whole file), and a refusal's
    # body is decoded only as far as the message shows.
    from lodge_egress import GuardedTransport

    with httpx.Client(
        timeout=timeout,
        transport=GuardedTransport(),
        follow_redirects=False,
        trust_env=False,
    ) as client:
        with client.stream(
            "GET",
            auth.url_for(probe_url),
            headers=bounded_request_headers({"Range": "bytes=0-0", **auth.headers_for(probe_url)}),
        ) as response:
            if response.is_error:
                body = b"".join(iter_bounded_body(response, BODY_LIMIT))
                raise refusal_error(response, body, auth.redact)
