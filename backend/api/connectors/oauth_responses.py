"""Safe connector OAuth redirects and customer-facing error responses."""

import logging
from urllib.parse import unquote, urlsplit

from fastapi import HTTPException, Request, status
from fastapi.responses import Response

from backend.api.connectors.oauth_popup import failed_sign_in
from backend.core.connectors.oauth import OAuthConfigError, OAuthFlowError, OAuthProviderSpec

logger = logging.getLogger(__name__)

#: What a provider answers when the saved client ID or secret is wrong.
_WRONG_KEYS = ("invalid_client", "bad_client_secret", "unauthorized_client")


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
    logger.warning("%s sign-in failed: %s", connector_type, exc)
    code = status.HTTP_503_SERVICE_UNAVAILABLE if not_configured else status.HTTP_400_BAD_REQUEST
    if "text/html" not in request.headers.get("accept", ""):
        raise HTTPException(
            status_code=code,
            detail="Provider sign-in is unavailable. Try again or contact Lodge administration.",
        ) from exc
    name = provider.display_name
    if not_configured:
        heading = f"{name} sign-in is not set up"
        reason = "Lodge administration must finish provider setup."
    else:
        heading = f"{name} did not accept the sign-in"
        reason = "Please try signing in again. If this continues, contact Lodge administration."
        if any(answer in str(exc) for answer in _WRONG_KEYS):
            reason = (
                f"{name} does not recognize the client ID or client secret saved in Lodge. "
                "An administrator can save them again, then try signing in again."
            )
    return failed_sign_in(request, heading, reason, _return_url(request), status_code=code)


def _return_url(request: Request) -> str:
    back = request.session.get("oauth_next")
    back = back if isinstance(back, str) and _is_safe_relative_path(back) else "/"
    return _frontend_redirect_target(back)


def _sign_in_stopped(
    request: Request, provider: OAuthProviderSpec, detail: str, *, cancelled: bool = False
) -> Response | None:
    """The readable page for a setup wizard's window; None leaves the JSON error."""
    from backend.api.connectors.oauth_session import S_SETUP_ONLY

    if request.session.get(S_SETUP_ONLY) is not True:
        return None
    name = provider.display_name
    heading = f"{name} sign-in was cancelled" if cancelled else f"{name} is not connected"
    return failed_sign_in(request, heading, detail, _return_url(request))
