"""ZoomInfo sign-in: a JWT from POST /authenticate, cached until it nears expiry.

ZoomInfo issues a JWT valid for 60 minutes and limits /authenticate to one
request per second, so the token is shared by every request of every client in
this process that uses the same credentials and is renewed after 55 minutes
(ZoomInfo's own guidance), or sooner when ZoomInfo rejects it with HTTP 401.

Two credential shapes sign in. A username and password are posted as JSON. A
username with a client id and private key sends a short-lived RS256 assertion
as a bearer token with no body (the claims below are those of ZoomInfo's
published ``api-auth-python-client``).
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable
from typing import Any

import httpx
import jwt

from backend.core.connectors.providers.rest_api import ProviderApi
from backend.core.connectors.sources.errors import ConnectorErrorKind, parse_retry_after

ORIGIN = "https://api.zoominfo.com"
AUTH_PATH = "/authenticate"
TOKEN_LIFETIME_SECONDS = 55 * 60
ASSERTION_LIFETIME_SECONDS = 300
ASSERTION_AUDIENCE = "enterprise_api"
ASSERTION_ISSUER = "api-client@zoominfo.com"
TIMEOUT_SECONDS = 30.0

CREDENTIAL_FIELDS = ("username", "password", "client_id", "private_key")


def credential_problem(credentials: dict[str, Any]) -> str | None:
    """Why these credentials cannot sign in, or ``None`` when they can."""
    given = {key: str(credentials.get(key) or "").strip() for key in CREDENTIAL_FIELDS}
    if not given["username"]:
        return "Enter the ZoomInfo username (the email address of the API user)."
    password = bool(given["password"])
    pki = bool(given["client_id"]) or bool(given["private_key"])
    if password and pki:
        return "Use either the password or the client ID and private key, not both."
    if password:
        return None
    if given["client_id"] and given["private_key"]:
        return None
    if pki:
        return "Key sign-in needs both the client ID and the private key."
    return "Enter the password, or the client ID and private key."


def _fingerprint(credentials: dict[str, Any]) -> str:
    material = "\0".join(str(credentials.get(key) or "").strip() for key in CREDENTIAL_FIELDS)
    return hashlib.sha256(material.encode()).hexdigest()


def _clean_key(private_key: str) -> str:
    """Pasted keys often carry indentation on every line, which breaks PEM parsing."""
    return "\n".join(line.strip() for line in private_key.strip().splitlines())


class ZoomInfoTokens:
    """Hands out the JWT for one set of credentials, signing in only when needed."""

    # token fingerprint -> (jwt, monotonic time it stops being used)
    _cache: dict[str, tuple[str, float]] = {}
    _lock = threading.Lock()

    def __init__(
        self,
        api: ProviderApi,
        credentials: Callable[[str], dict[str, Any]],
        *,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], float] = time.time,
        http_post: Callable[..., httpx.Response] | None = None,
    ) -> None:
        self.api = api
        self.credentials = credentials
        self.clock = clock
        self.now = now
        self.http_post = http_post or httpx.post

    def __call__(self, action: str) -> str:
        credentials = self.credentials(action)
        problem = credential_problem(credentials)
        if problem:
            raise self.api.fail(
                f"Reconnect ZoomInfo: {problem}", kind=ConnectorErrorKind.AUTH_REVOKED
            )
        key = _fingerprint(credentials)
        # Held across the request: concurrent callers wait for one sign-in
        # instead of each spending the one-per-second /authenticate allowance.
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None and self.clock() < cached[1]:
                return cached[0]
            token = self._sign_in(credentials)
            self._cache[key] = (token, self.clock() + TOKEN_LIFETIME_SECONDS)
            return token

    def invalidate(self, rejected: str) -> None:
        """Forget a token ZoomInfo rejected, unless a newer one already replaced it."""
        with self._lock:
            for key, (token, _) in list(self._cache.items()):
                if token == rejected:
                    del self._cache[key]

    def _sign_in(self, credentials: dict[str, Any]) -> str:
        username = str(credentials["username"]).strip()
        headers = {"Accept": "application/json"}
        body: dict[str, Any] | None = None
        if str(credentials.get("password") or "").strip():
            body = {"username": username, "password": str(credentials["password"])}
        else:
            headers["Authorization"] = f"Bearer {self._assertion(username, credentials)}"
        try:
            response = self.http_post(
                f"{ORIGIN}{AUTH_PATH}", json=body, headers=headers, timeout=TIMEOUT_SECONDS
            )
        except httpx.RequestError as exc:
            raise self.api.fail("ZoomInfo sign-in did not complete. Retry.") from exc
        return self._token(response)

    def _assertion(self, username: str, credentials: dict[str, Any]) -> str:
        issued = int(self.now())
        claims = {
            "aud": ASSERTION_AUDIENCE,
            "iss": ASSERTION_ISSUER,
            "iat": issued,
            "exp": issued + ASSERTION_LIFETIME_SECONDS,
            "client_id": str(credentials["client_id"]).strip(),
            "username": username,
        }
        try:
            return jwt.encode(
                claims, _clean_key(str(credentials["private_key"])), algorithm="RS256"
            )
        except (ValueError, TypeError, jwt.PyJWTError) as exc:
            raise self.api.fail(
                "Reconnect ZoomInfo: the private key could not be read. Paste the whole key, "
                "including the BEGIN and END lines.",
                kind=ConnectorErrorKind.AUTH_REVOKED,
            ) from exc

    def _token(self, response: httpx.Response) -> str:
        try:
            data: Any = response.json()
        except ValueError:
            data = {"body": response.text}
        if response.status_code in (400, 401, 403):
            raise self.api.fail(
                "Reconnect ZoomInfo: it rejected the sign-in. Check the username and "
                "password, or the client ID and private key.",
                status_code=response.status_code,
                response=data,
                kind=ConnectorErrorKind.AUTH_REVOKED,
            )
        if response.status_code >= 300:
            raise self.api.fail(
                f"ZoomInfo rejected the sign-in request (HTTP {response.status_code}).",
                status_code=response.status_code,
                response=data,
                retry_after=parse_retry_after(response.headers),
            )
        token = data.get("jwt") if isinstance(data, dict) else None
        if not isinstance(token, str) or not token:
            raise self.api.fail(
                "ZoomInfo did not return an access token.",
                status_code=response.status_code,
                response=data,
            )
        return token


__all__ = ["ORIGIN", "ZoomInfoTokens", "credential_problem"]
