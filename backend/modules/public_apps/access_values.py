"""Shape checks for the values a publisher types into a public app's access settings.

Shared by the access policy and the identity-provider presets, which build URLs
out of the same kinds of value.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

MAX_URL_CHARS = 2048

CONTROL_CHARACTERS = re.compile(r"[\x00-\x20\x7f]")
HOST = re.compile(
    r"^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
#: An origin exactly as it is written into the hosted page's frame policy.
EMBED_ORIGIN = re.compile(r"^https://[a-z0-9.-]{1,253}(?::[0-9]{1,5})?$")


class InvalidPublicAppAccess(ValueError):
    """The access settings cannot be saved as given; the message says why."""


def text_value(value: Any, *, field: str, max_chars: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidPublicAppAccess(f"{field} is required.")
    value = value.strip()
    if len(value) > max_chars:
        raise InvalidPublicAppAccess(f"{field} must be at most {max_chars} characters.")
    if CONTROL_CHARACTERS.search(value):
        raise InvalidPublicAppAccess(f"{field} may not contain spaces or control characters.")
    return value


def string_list(value: Any, *, field: str, max_items: int) -> list[Any]:
    if not isinstance(value, list):
        raise InvalidPublicAppAccess(f"{field} must be a list.")
    if len(value) > max_items:
        raise InvalidPublicAppAccess(f"{field} may have at most {max_items} entries.")
    return value


def https_url(value: Any, *, field: str) -> str:
    """An absolute https URL naming a DNS host, with no credentials and no fragment."""

    url = text_value(value, field=field, max_chars=MAX_URL_CHARS)
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise InvalidPublicAppAccess(f"{field} is not a valid URL.") from exc
    if parts.scheme != "https" or not HOST.fullmatch((parts.hostname or "").lower()):
        raise InvalidPublicAppAccess(f"{field} must be an https URL with a host name.")
    if parts.username is not None or parts.password is not None:
        raise InvalidPublicAppAccess(f"{field} may not contain credentials.")
    if parts.fragment:
        raise InvalidPublicAppAccess(f"{field} may not contain a fragment (#...).")
    if port == 0:
        raise InvalidPublicAppAccess(f"{field} has an invalid port.")
    return url


def https_origin(value: Any, *, field: str) -> str:
    """An exact https origin, normalized: lowercase host, default port dropped."""

    raw = text_value(value, field=field, max_chars=MAX_URL_CHARS)
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError as exc:
        raise InvalidPublicAppAccess(f"{raw} is not a valid origin.") from exc
    host = (parts.hostname or "").lower()
    if (
        parts.scheme != "https"
        or not HOST.fullmatch(host)
        or parts.username is not None
        or parts.password is not None
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or port == 0
    ):
        raise InvalidPublicAppAccess(
            f"{raw} is not an https origin. Use the form https://app.example.com, "
            "with no path and no wildcard."
        )
    origin = f"https://{host}" + (f":{port}" if port not in (None, 443) else "")
    if not EMBED_ORIGIN.fullmatch(origin):
        raise InvalidPublicAppAccess(f"{raw} is not an https origin.")
    return origin


def embed_origin(value: Any) -> str:
    return https_origin(value, field="Embed origin")


__all__ = [
    "CONTROL_CHARACTERS",
    "EMBED_ORIGIN",
    "HOST",
    "MAX_URL_CHARS",
    "InvalidPublicAppAccess",
    "embed_origin",
    "https_origin",
    "https_url",
    "string_list",
    "text_value",
]
