"""Safe connector OAuth redirects and customer-facing error responses."""

import html
from urllib.parse import unquote, urlsplit

from fastapi import HTTPException, Request, status
from fastapi.responses import HTMLResponse, Response

from backend.core.connectors.oauth import OAuthConfigError, OAuthFlowError, OAuthProviderSpec


def _is_safe_relative_path(value: str | None) -> bool:
    r"""Single-source-of-truth check for a same-origin in-app path.

    Must start with a single '/' and contain no characters browsers
    might normalize into a host (//, /\, /%2f, /%5c, /%2F, /%5C).
    Defends against open-redirect bypasses like '/\evil.com' which
    Chrome/Firefox/Safari rewrite to '//evil.com', and also against
    percent-encoded variants that pass a naive literal check but get
    decoded by the browser at redirect time.

    We `unquote` first so `/%2fevil.com` is checked as `//evil.com`,
    which correctly fails the `value[1] in ("/", "\\")` guard.
    """
    if not value:
        return False
    decoded = unquote(value)
    if not decoded.startswith("/"):
        return False
    if len(decoded) >= 2 and decoded[1] in ("/", "\\"):
        return False
    # Browsers drop tabs and newlines from URLs, so "/\t/evil.com" would
    # become "//evil.com"; no in-app path carries a control character.
    if any(ch < " " or ch == "\x7f" for ch in decoded):
        return False
    return True


def _frontend_redirect_target(path: str) -> str:
    from backend.config import settings

    base = settings.frontend_url
    if not base and settings.debug:
        base = settings.cors_origins[0] if settings.cors_origins else ""
    if not base:
        return path
    return f"{base.rstrip('/')}{path}"


def _connector_redirect_uri(
    *,
    request: Request,
    connector_type: str,
) -> str:
    """Build the provider-facing callback URL for connector OAuth.

    Providers compare this value byte-for-byte with the callback URL
    registered in their console. In production, prefer the configured
    public app origin over the inbound request's Host/Proto headers so
    reverse-proxy quirks do not create redirect_uri_mismatch failures.
    """
    route_url = request.url_for("oauth_callback", connector_type=connector_type)

    from backend.config import settings

    public_base_url = settings.connector_oauth_base_url.strip() or settings.frontend_url.strip()
    if not public_base_url:
        return str(route_url)

    route_path = urlsplit(str(route_url)).path
    return f"{public_base_url.rstrip('/')}{route_path}"


def _oauth_error(
    request: Request,
    connector_type: str,
    provider: OAuthProviderSpec,
    exc: OAuthConfigError | OAuthFlowError,
) -> Response:
    """Report a missing or rejected OAuth app for either half of the flow.

    API clients get the JSON error (503 when the app is not set up, 400 when
    the provider rejected it). A browser that followed the Authorize link or
    came back from the provider gets a readable page instead, pointing at the
    connector sign-in settings where a tenant administrator can fix it.
    """
    not_configured = isinstance(exc, OAuthConfigError)
    code = status.HTTP_503_SERVICE_UNAVAILABLE if not_configured else status.HTTP_400_BAD_REQUEST
    if "text/html" not in request.headers.get("accept", ""):
        raise HTTPException(
            status_code=code,
            detail="Provider sign-in is unavailable. Try again or contact Lodge administration.",
        ) from exc
    name = html.escape(provider.display_name)
    heading = (
        f"{name} sign-in is not set up" if not_configured else f"{name} did not accept the sign-in"
    )
    reason = (
        "Lodge administration must finish provider setup."
        if not_configured
        else "Please try signing in again. If this continues, contact Lodge administration."
    )
    back = request.session.get("oauth_next")
    back = back if isinstance(back, str) and _is_safe_relative_path(back) else "/"
    settings_url = html.escape(_frontend_redirect_target(back))
    return HTMLResponse(
        status_code=code,
        content=(
            f"<!doctype html><title>{heading}</title><h1>{heading}</h1><p>{reason}</p>"
            f'<p><a href="{settings_url}">Return to Lodge</a></p>'
        ),
    )
