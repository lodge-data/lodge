"""nginx_verify's checks of the public-app edge: credentials, CORS passthrough, framing.

Run by ``scripts/nginx/nginx_verify.py`` against the real nginx.conf and its stub API,
which answers the frame-policy subrequest with these values.
"""

from __future__ import annotations

import http.client
import json
import re
import ssl
from collections.abc import Callable
from typing import Any

Request = Callable[..., tuple[int, dict[str, str]]]

# The stub API's frame policy: one signed-in app with an embed origin, one link
# whose policy cannot be read.
FRAME_POLICY_PATH = "/api/public-apps/frame-ancestors"
EMBEDDED_LINK = "exapp_" + "1" * 48
FAILING_LINK = "exapp_" + "f" * 48
EMBED_ORIGIN = "https://fans.example.com"


def check_public_app_api(checks: Any, request: Request, host: str, port: int) -> None:
    """A public app's API requests reach the API with no session a visitor could ride.

    The link or app id is in the path and an end-user token from the app
    owner's identity provider may ride in Authorization, which is passed on;
    cookies, tenant and branch headers are dropped, and the address the API
    admits the request under is nginx's view of the client, never a forwarded
    header it was sent. Origin passes through and nginx adds no CORS headers:
    the API answers CORS per external app.
    """

    status, headers = request(
        host,
        port,
        "/api/public-apps/exapp_" + "0" * 48 + "/ontology/entities/page",
        headers={
            "Cookie": "access_token=session; session=oidc; lodge_guest_google=sign-in",
            "Authorization": "Bearer end-user-token",
            "X-Tenant-Id": "00000000-0000-4000-8000-000000000001",
            "X-Lodge-Branch-Id": "00000000-0000-4000-8000-000000000002",
            "X-Forwarded-For": "203.0.113.9",
            "Origin": EMBED_ORIGIN,
        },
    )
    checks.check(
        status == 200
        and headers.get("x-stub-forwarded") == "Authorization"
        and headers.get("x-stub-forwarded-for") == "127.0.0.1",
        "a public app request reaches the API with only its end-user token and nginx's address",
        f"status={status} forwarded={headers.get('x-stub-forwarded')} "
        f"xff={headers.get('x-stub-forwarded-for')}",
    )
    checks.check(
        headers.get("x-stub-origin") == EMBED_ORIGIN
        and "access-control-allow-origin" not in headers,
        "a public app request keeps its Origin and nginx adds no CORS header",
        f"origin={headers.get('x-stub-origin')} acao={headers.get('access-control-allow-origin')}",
    )
    status, headers = request(
        host,
        port,
        "/api/public-apps/guest/google/callback?state=test",
        headers={
            "Cookie": "access_token=session; session=oidc; lodge_guest_google=sign-in",
            "X-Tenant-Id": "00000000-0000-4000-8000-000000000001",
            "X-Lodge-Branch-Id": "00000000-0000-4000-8000-000000000002",
        },
    )
    checks.check(
        status == 200
        and headers.get("x-stub-forwarded") == "Cookie"
        and headers.get("x-stub-cookie") == "lodge_guest_google=sign-in",
        "only the guest sign-in cookie reaches the Google callback",
        f"status={status} forwarded={headers.get('x-stub-forwarded')}",
    )
    status, headers = request(
        host,
        port,
        f"/api/public-apps/lapp_{'0' * 32}/ontology/entities/page",
        headers={
            "Origin": EMBED_ORIGIN,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
        method="OPTIONS",
    )
    checks.check(
        status == 204
        and headers.get("x-stub-method") == "OPTIONS"
        and headers.get("x-stub-origin") == EMBED_ORIGIN
        and "access-control-allow-origin" not in headers,
        "a CORS preflight to a public app reaches the API untouched",
        f"status={status} method={headers.get('x-stub-method')} "
        f"acao={headers.get('access-control-allow-origin')}",
    )
    status, _ = request(
        host,
        port,
        f"/api/public-apps/exapp_{'0' * 48}/ontology/entities/batch?q={'a' * 4096}",
        headers={"Authorization": "Bearer " + "x" * 256},
    )
    checks.check(
        status == 200,
        "a public app GET query body at the 4 KiB bridge cap fits nginx header buffers",
        f"status={status}",
    )
    chunk_path = (
        f"/api/public-apps/exapp_{'0' * 48}/files/upload/sessions/"
        "00000000-0000-4000-8000-000000000002/chunks/0"
    )
    payload = b"a" * (512 * 1024)
    conn = http.client.HTTPSConnection(
        "127.0.0.1", port, context=ssl._create_unverified_context(), timeout=10
    )
    try:
        conn.request(
            "PUT",
            chunk_path,
            body=payload,
            headers={
                "Host": host,
                "Cookie": "access_token=session; session=oidc",
                "Authorization": "Bearer lov_member",
                "X-Tenant-Id": "00000000-0000-4000-8000-000000000001",
                "X-Lodge-Branch-Id": "00000000-0000-4000-8000-000000000002",
                "X-Forwarded-For": "203.0.113.9",
                "Content-Type": "application/octet-stream",
            },
        )
        resp = conn.getresponse()
        body = json.loads(resp.read())
        chunk_headers = {k.lower(): v for k, v in resp.getheaders()}
    finally:
        conn.close()
    checks.check(
        resp.status == 200
        and body.get("bytes") == len(payload)
        and chunk_headers.get("x-stub-forwarded") == "Authorization"
        and chunk_headers.get("x-stub-forwarded-for") == "127.0.0.1",
        "a public app upload chunk streams above 256 KiB while stripping Lodge headers",
        f"status={resp.status} bytes={body.get('bytes')} "
        f"forwarded={chunk_headers.get('x-stub-forwarded')} "
        f"xff={chunk_headers.get('x-stub-forwarded-for')}",
    )
    conn = http.client.HTTPSConnection(
        "127.0.0.1", port, context=ssl._create_unverified_context(), timeout=10
    )
    try:
        conn.request(
            "POST",
            f"/api/public-apps/exapp_{'0' * 48}/ontology/entities/page",
            body=payload,
            headers={"Host": host, "Content-Type": "application/json"},
        )
        oversized = conn.getresponse()
        oversized.read()
    finally:
        conn.close()
    checks.check(
        oversized.status == 413,
        "ordinary public app JSON endpoints still reject bodies above 256 KiB",
        f"status={oversized.status}",
    )


def check_public_app_page_framing(checks: Any, request: Request, host: str, port: int) -> None:
    """The hosted page's frame policy adds a signed-in app's embed origins, and only those.

    nginx asks the API (an auth subrequest) once per page load. A failure to
    ask still serves the page, with the default policy.
    """

    default = "frame-ancestors 'self' https://joinlodge.com https://*.joinlodge.com"
    for origin in ("app.lodgelabs.ai", "lodgeplatform.com", host):
        for path in (
            "/a/" + FAILING_LINK,
            "/a/" + "exapp_" + "0" * 48,
            "/app-preview-host.html",
            "/",
        ):
            status, headers = request(origin, port, path)
            if origin == "lodgeplatform.com" and path == "/":
                checks.check(
                    status == 301 and headers.get("location") == "https://app.lodgelabs.ai/",
                    "legacy lodgeplatform.com root redirects to app.lodgelabs.ai",
                    f"status={status} location={headers.get('location')}",
                )
                continue
            csp = headers.get("content-security-policy", "")
            ancestors = csp.partition("frame-ancestors ")[2].partition(";")[0].split()
            allowed = origin in ("app.lodgelabs.ai", "lodgeplatform.com") and path != "/"
            checks.check(
                status == 200 and bool(ancestors)
                and ("https://lodgelabs.ai" in ancestors) == allowed
                and "https://*.lodgelabs.ai" not in ancestors,
                f"story framing on {origin} for {path.split('/')[1] or 'root'}",
                f"status={status} ancestors={ancestors}",
            )
    www_status, www_headers = request("www.lodgeplatform.com", port, "/login")
    checks.check(
        www_status == 301 and www_headers.get("location") == "https://app.lodgelabs.ai/login",
        "www.lodgeplatform.com redirects directly to app.lodgelabs.ai",
        f"status={www_status} location={www_headers.get('location')}",
    )
    api_status, _ = request("lodgeplatform.com", port, "/healthz/ready")
    checks.check(
        api_status == 200,
        "legacy lodgeplatform.com non-browser health/API routes still serve directly",
        f"status={api_status}",
    )
    for link, expected, description in (
        ("exapp_" + "0" * 48, default + ";", "a public app page has the default frame policy"),
        (
            EMBEDDED_LINK,
            f"{default} {EMBED_ORIGIN};",
            "a signed-in app's page may also be framed by its embed origins",
        ),
        (
            FAILING_LINK,
            default + ";",
            "a public app page is still served when its frame policy cannot be asked",
        ),
    ):
        status, headers = request(host, port, f"/a/{link}")
        # An empty origin list leaves a space before the semicolon; same policy.
        csp = re.sub(r"\s+;", ";", headers.get("content-security-policy", ""))
        checks.check(
            status == 200
            and csp.endswith(expected)
            and headers.get("referrer-policy") == "no-referrer"
            and "frame-src 'self'" in csp,
            description,
            f"status={status} csp-tail={csp[-120:]}",
        )


__all__ = [
    "EMBEDDED_LINK",
    "EMBED_ORIGIN",
    "FAILING_LINK",
    "FRAME_POLICY_PATH",
    "check_public_app_api",
    "check_public_app_page_framing",
]
