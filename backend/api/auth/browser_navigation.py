"""Sign-in for API routes a browser opens as a page, not through the web app.

The web app renews an expired access cookie before retrying a request. A
link or ``window.location`` navigation to an API route never passes through
that, so a stale access cookie would answer the person with a bare JSON 401
even though their refresh cookie still holds a valid session. These routes
renew the session themselves, and send a person with no session to sign in
and come back.
"""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import HTTPException, Request, Response, status
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials

from backend.api.auth.dependencies import _set_auth_cookies, get_current_user, security
from backend.core.auth.base import AuthProvider, AuthToken, AuthUser


def _here(request: Request) -> str:
    query = request.url.query
    return f"{request.url.path}?{query}" if query else request.url.path


def sign_in_redirect(request: Request) -> RedirectResponse:
    """Lodge's sign-in page, returning to this same address afterwards."""
    from backend.api.connectors.oauth_responses import _frontend_redirect_target

    target = _frontend_redirect_target(f"/login?{urlencode({'next': _here(request)})}")
    return RedirectResponse(target, status_code=status.HTTP_302_FOUND)


async def navigation_user(
    request: Request, auth: AuthProvider
) -> tuple[AuthUser, AuthToken | None] | Response:
    """The signed-in person, renewing an expired session from its refresh cookie.

    Returns the user and, when the session was renewed, the new tokens the
    caller must set on its response. Returns a redirect to sign-in when there
    is no session to renew. Any refusal other than "not signed in" (a 403,
    a host-tenant mismatch on a valid session) is raised as usual.
    """
    try:
        return await get_current_user(request, await security(request), auth), None
    except HTTPException as exc:
        if exc.status_code != status.HTTP_401_UNAUTHORIZED:
            raise
    if not request.cookies.get("refresh_token"):
        return sign_in_redirect(request)

    from backend.api.auth_core_routes.session import refresh_session

    refreshed = await refresh_session(request, auth)
    if isinstance(refreshed, JSONResponse):
        redirect = sign_in_redirect(request)
        # Carry the cookie deletions the refusal made.
        for name, value in refreshed.raw_headers:
            if name == b"set-cookie":
                redirect.raw_headers.append((name, value))
        return redirect
    token, _ = refreshed
    renewed = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token.access_token)
    return await get_current_user(request, renewed, auth), token


def with_renewed_session(response: Response, token: AuthToken | None, request: Request) -> Response:
    """Set the renewed session's cookies on the route's response."""
    if token is not None:
        _set_auth_cookies(response, token, request)
    return response


__all__ = ["navigation_user", "sign_in_redirect", "with_renewed_session"]
