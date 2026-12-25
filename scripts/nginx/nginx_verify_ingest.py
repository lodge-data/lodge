"""nginx_verify's checks of the same-origin PostHog proxy at ``/ingest``.

Run by ``scripts/nginx/nginx_verify.py`` against the real nginx.conf, with the
PostHog upstreams pointed at the stub. The web app sends product analytics
to ``/ingest`` so the CSP can stay ``script-src 'self'``. What matters is
what crosses to the vendor: the path without the ``/ingest`` prefix, the
vendor's own Host, and none of Lodge's credentials or the visitor's address.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

Request = Callable[..., tuple[int, dict[str, str]]]

_CREDENTIALS = {
    "Cookie": "lodge_session=secret-session",
    "Authorization": "Bearer secret-token",
    "X-Forwarded-For": "203.0.113.9",
    "Referer": "https://lodge.example/p/1/search?q=Acme",
}


def _check_forward(
    checks: Any,
    request: Request,
    host: str,
    port: int,
    *,
    path: str,
    upstream_path: str,
    upstream_host: str,
) -> None:
    status, headers = request(host, port, path, headers=_CREDENTIALS)
    checks.check(
        status == 200 and headers.get("x-stub-path") == upstream_path,
        f"{path} reaches PostHog as {upstream_path}",
        f"status={status} upstream_path={headers.get('x-stub-path')}",
    )
    checks.check(
        headers.get("x-stub-host") == upstream_host,
        f"{path} is sent with PostHog's Host",
        f"host={headers.get('x-stub-host')}",
    )
    checks.check(
        headers.get("x-stub-forwarded") == "none"
        and not headers.get("x-stub-forwarded-for")
        and not headers.get("x-stub-real-ip"),
        f"{path} forwards no Lodge credential, page URL or visitor address",
        f"forwarded={headers.get('x-stub-forwarded')} "
        f"xff={headers.get('x-stub-forwarded-for')!r} real_ip={headers.get('x-stub-real-ip')!r}",
    )
    checks.check(
        "frame-src" in headers.get("content-security-policy", ""),
        f"{path} keeps the site CSP",
        f"csp={headers.get('content-security-policy', '(none)')[:60]}",
    )


def check_ingest_proxy(checks: Any, request: Request, host: str, port: int) -> None:
    """Events and static assets go to their PostHog hosts, stripped of credentials."""

    _check_forward(
        checks,
        request,
        host,
        port,
        path="/ingest/e/?ip=0",
        upstream_path="/e/?ip=0",
        upstream_host="us.i.posthog.com",
    )
    _check_forward(
        checks,
        request,
        host,
        port,
        path="/ingest/static/array.js",
        upstream_path="/static/array.js",
        upstream_host="us-assets.i.posthog.com",
    )


__all__ = ["check_ingest_proxy"]
