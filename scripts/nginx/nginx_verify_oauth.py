"""nginx_verify's checks of the /.well-known/ documents MCP clients and directories fetch.

Run by ``scripts/nginx/nginx_verify.py`` against the real nginx.conf and its stub API.
The documents live at the origin root, under ``/.well-known/``, which the
server block otherwise refuses as a dot path.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

Request = Callable[..., tuple[int, dict[str, str]]]

DISCOVERY_PATHS = (
    "/.well-known/oauth-authorization-server",
    "/.well-known/oauth-protected-resource",
    "/.well-known/oauth-protected-resource/api/mcp",
    # Domain proofs AI-agent directories read (backend/api/mcp/directory_proofs.py).
    "/.well-known/mcp-registry-auth",
    "/.well-known/openai-apps-challenge",
    "/.well-known/glama.json",
)
# Near misses of the proof paths, which the exact-path regex must not admit.
REFUSED_PATHS = ("/.well-known/secrets.txt", "/.well-known/glama.jsonx", "/.well-known/glamaxjson")


def check_oauth_discovery(checks: Any, request: Request, host: str, port: int) -> None:
    """Discovery reaches the API; every other dot path stays refused at the edge."""

    for path in DISCOVERY_PATHS:
        status, headers = request(host, port, path)
        checks.check(
            status == 200 and "x-stub-forwarded" in headers,
            f"{path} is proxied to the API",
            f"status={status} reached_api={'x-stub-forwarded' in headers}",
        )
    for path in REFUSED_PATHS:
        status, headers = request(host, port, path)
        checks.check(
            status in (403, 404) and "x-stub-forwarded" not in headers,
            f"other /.well-known/ paths stay refused ({path})",
            f"status={status}",
        )
    status, headers = request(host, port, "/.git/config")
    checks.check(status in (403, 404), "dotfiles stay refused", f"status={status}")


__all__ = ["DISCOVERY_PATHS", "REFUSED_PATHS", "check_oauth_discovery"]
