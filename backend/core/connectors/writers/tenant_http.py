"""Send a reviewed JSON write to one provider tenant over guarded public HTTPS."""

import json

import httpx
from lodge_egress import EgressError, fetch, is_public_http_url

from backend.core.connectors.writers import ConnectorWriteError
from backend.core.connectors.writers.http import ProviderResponse


def tenant_request(provider, method, url, *, token=None, headers=None, json_body, before_send):
    encoded = json.dumps(json_body, allow_nan=False).encode()
    if before_send:
        before_send()
    try:
        result = fetch(
            url,
            authorizer=lambda target: target == url and is_public_http_url(target),
            method=method,
            allowed_methods=frozenset({method}),
            max_redirects=0,
            headers={
                **(headers if headers is not None else {"Authorization": f"Bearer {token}"}),
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            body=encoded,
            max_bytes=32 * 1024 * 1024,
            timeout_seconds=30,
            deadline_seconds=30,
        )
    except (EgressError, httpx.TransportError) as exc:
        raise ConnectorWriteError(
            f"{provider} delivery was not confirmed ({type(exc).__name__})."
        ) from exc
    if result.truncated:
        raise ConnectorWriteError(
            f"{provider} response exceeded 32 MiB. Check the provider record."
        )
    text = result.body.decode("utf-8", errors="replace")
    try:
        payload = json.loads(result.body) if result.body else None
    except (ValueError, UnicodeDecodeError):
        payload = None
    return ProviderResponse(result.status, httpx.Headers(result.headers), payload, text)
