#!/usr/bin/env python3
"""Is the app preview host's inline script allowed by the CSP served with it?

    scripts/security/app_preview_csp_check.py HOST [PORT]

Reads ``/app-preview-host.html`` from the edge on 127.0.0.1 and compares the
script and the policy of that one response, which is what a browser does. The
post-deploy smoke runs it on every deploy and ``scripts/nginx/nginx_verify.py`` runs
it against the sandboxed edge. Stdlib only: it runs on the app host. It parses
the page itself instead of sharing the frontend sync's code, so a mistake there
cannot also hide here.

Exit 0 when the browser would run the script, 1 with the reason when not.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import re
import ssl
import sys

HOST_PATH = "/app-preview-host.html"
BOOTSTRAP = re.compile(rb'<script id="lodge-app-preview-bootstrap">(.*?)</script>', re.DOTALL)


def blocked_reason(body: bytes, policies: list[str]) -> str | None:
    """Why a browser would refuse the bootstrap, or None when it runs."""

    script = BOOTSTRAP.search(body)
    if script is None:
        return "the served page has no bootstrap script"
    if not policies:
        return "the page is served without a Content-Security-Policy"
    digest = base64.b64encode(hashlib.sha256(script.group(1)).digest()).decode()
    for policy in policies:
        directives = [directive.split() for directive in policy.split(";")]
        sources = next((words[1:] for words in directives if words[:1] == ["script-src"]), [])
        if f"'sha256-{digest}'" not in sources:
            return f"script hash sha256-{digest} is not in script-src {' '.join(sources)}"
    return None


def fetch(host: str, port: int) -> tuple[int, bytes, list[str]]:
    """The preview host over loopback; the Host header picks the server block."""

    # The certificate is validated by real clients; this is a loopback check of
    # behaviour, like the curl calls in post_deploy_smoke.sh.
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    connection = http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=15)
    try:
        connection.request("GET", HOST_PATH, headers={"Host": host})
        response = connection.getresponse()
        policies = response.headers.get_all("Content-Security-Policy") or []
        return response.status, response.read(), policies
    finally:
        connection.close()


def check_served_host(host: str, port: int) -> tuple[bytes, str | None]:
    """The served page, and why a browser would not run it (None when it would)."""

    try:
        status, body, policies = fetch(host, port)
    except (OSError, http.client.HTTPException) as error:
        return b"", f"could not read {HOST_PATH}: {error}"
    if status != 200:
        return body, f"{HOST_PATH} answered HTTP {status}"
    return body, blocked_reason(body, policies)


def main(argv: list[str]) -> int:
    if len(argv) not in (1, 2):
        print("usage: app_preview_csp_check.py HOST [PORT]", file=sys.stderr)
        return 2
    _body, problem = check_served_host(argv[0], int(argv[1]) if len(argv) == 2 else 443)
    if problem:
        print(problem)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
