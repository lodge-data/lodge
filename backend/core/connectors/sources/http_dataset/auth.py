"""Configurable outbound authentication for the HTTP dataset connector.

Turns the connector's ``auth_*`` config plus its encrypted credentials into the
headers / query params to attach to each dataset request. Four schemes are
supported: an API key in a header, an API key in a query parameter, a bearer
token, and HTTP basic auth.

The credential is **scoped to the dataset URL's host**: :class:`DatasetAuth`
only emits it for requests whose host matches, so a redirect to any other host
drops the credential rather than re-sending it off-site. This mirrors how
``requests`` strips ``Authorization`` across hosts and keeps a user's key from
leaking to a redirect target.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

AUTH_NONE = "none"
AUTH_API_KEY_HEADER = "api_key_header"
AUTH_API_KEY_QUERY = "api_key_query"
AUTH_BEARER = "bearer"
AUTH_BASIC = "basic"
AUTH_TYPES: tuple[str, ...] = (
    AUTH_NONE,
    AUTH_API_KEY_HEADER,
    AUTH_API_KEY_QUERY,
    AUTH_BEARER,
    AUTH_BASIC,
)


class DatasetAuthConfigError(ValueError):
    """The ``auth_*`` config or its credentials are missing or invalid."""


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def _cfg_str(config: dict[str, Any], key: str) -> str:
    value = config.get(key)
    return value.strip() if isinstance(value, str) else ""


def _cred_str(credentials: dict[str, Any], key: str) -> str:
    if not isinstance(credentials, dict):
        return ""
    value = credentials.get(key)
    return value.strip() if isinstance(value, str) else ""


@dataclass(frozen=True)
class DatasetAuth:
    """Resolved request auth, scoped to ``host``. Use the accessors so the
    host-scoping is never bypassed."""

    host: str
    headers: dict[str, str] = field(default_factory=dict)
    params: dict[str, str] = field(default_factory=dict)

    def _applies_to(self, url: str) -> bool:
        # The credential is only ever sent to the configured host over https, so
        # neither a cross-host redirect nor a same-host https->http downgrade can
        # receive it in plaintext or off-site.
        parts = urlsplit(url)
        return (parts.hostname or "").lower() == self.host and parts.scheme == "https"

    def headers_for(self, url: str) -> dict[str, str]:
        """Auth headers for ``url`` -- empty unless ``url`` is the configured host
        over https."""
        return dict(self.headers) if self._applies_to(url) else {}

    def url_for(self, url: str) -> str:
        """``url`` with the auth query params appended -- unchanged unless ``url``
        is the configured host over https and there are params to add."""
        if not self.params or not self._applies_to(url):
            return url
        parts = urlsplit(url)
        query = parse_qsl(parts.query, keep_blank_values=True)
        query.extend(self.params.items())
        return urlunsplit(parts._replace(query=urlencode(query)))

    def redact(self, text: str) -> str:
        """Mask any credential that this auth places in the URL (the query-param
        scheme) so it cannot survive into a persisted error message or log line
        -- e.g. an httpx error that echoes the requested URL."""
        secrets = [*self.params.values()]
        # A header credential too: a refusal body can echo the key back, and
        # it is now part of the reported error. ``Bearer <key>`` and
        # ``<prefix><key>`` mask both the whole value and the bare key.
        for value in self.headers.values():
            secrets.extend([value, value.rsplit(" ", 1)[-1]])
        for secret in sorted({value for value in secrets if value}, key=len, reverse=True):
            text = text.replace(secret, "***")
        return text


def _pasted_key(value: str) -> str:
    """A key as people paste it: surrounding whitespace and a copied ``Bearer ``
    prefix are not part of it (the scheme adds its own prefix)."""

    key = value.strip()
    if key.lower().startswith("bearer "):
        key = key[len("bearer ") :].strip()
    return key


def build_dataset_auth(
    config: dict[str, Any],
    credentials: dict[str, Any],
    *,
    dataset_url: str,
) -> DatasetAuth:
    """Resolve the connector's auth config + credentials into a
    :class:`DatasetAuth` scoped to ``dataset_url``'s host.

    Raises :class:`DatasetAuthConfigError` when the selected scheme is missing a
    required field or credential, so a misconfigured connector fails at config
    time with an actionable message rather than on the first (unauthenticated)
    request.
    """
    host = _host(dataset_url)
    auth_type = _cfg_str(config, "auth_type") or AUTH_NONE
    if auth_type not in AUTH_TYPES:
        raise DatasetAuthConfigError(f"auth_type must be one of {', '.join(AUTH_TYPES)}")
    if auth_type == AUTH_NONE:
        return DatasetAuth(host=host)
    # A credential must never be sent over plaintext HTTP -- require TLS so the
    # key/token/password is not readable on the wire.
    if urlsplit(dataset_url).scheme != "https":
        raise DatasetAuthConfigError(
            "authenticated dataset_url must use https (a credential must not be "
            "sent over plaintext http)"
        )

    api_key = _pasted_key(_cred_str(credentials, "api_key"))

    if auth_type == AUTH_API_KEY_HEADER:
        header_name = _cfg_str(config, "auth_header_name")
        if not header_name:
            raise DatasetAuthConfigError("auth_header_name is required for api_key_header auth")
        if not api_key:
            raise DatasetAuthConfigError("credentials.api_key is required for api_key_header auth")
        prefix = config.get("auth_value_prefix")
        prefix = prefix if isinstance(prefix, str) else ""
        return DatasetAuth(host=host, headers={header_name: f"{prefix}{api_key}"})

    if auth_type == AUTH_API_KEY_QUERY:
        param = _cfg_str(config, "auth_query_param")
        if not param:
            raise DatasetAuthConfigError("auth_query_param is required for api_key_query auth")
        if not api_key:
            raise DatasetAuthConfigError("credentials.api_key is required for api_key_query auth")
        return DatasetAuth(host=host, params={param: api_key})

    if auth_type == AUTH_BEARER:
        if not api_key:
            raise DatasetAuthConfigError("credentials.api_key is required for bearer auth")
        return DatasetAuth(host=host, headers={"Authorization": f"Bearer {api_key}"})

    # AUTH_BASIC
    username = _cfg_str(config, "auth_username")
    password = _cred_str(credentials, "password")
    if not username:
        raise DatasetAuthConfigError("auth_username is required for basic auth")
    if not password:
        raise DatasetAuthConfigError("credentials.password is required for basic auth")
    token = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
    return DatasetAuth(host=host, headers={"Authorization": f"Basic {token}"})


__all__ = [
    "AUTH_API_KEY_HEADER",
    "AUTH_API_KEY_QUERY",
    "AUTH_BASIC",
    "AUTH_BEARER",
    "AUTH_NONE",
    "AUTH_TYPES",
    "DatasetAuth",
    "DatasetAuthConfigError",
    "build_dataset_auth",
]
