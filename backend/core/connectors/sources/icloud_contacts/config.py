"""Configuration, constants, and validation helpers for iCloud Contacts."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlparse

_DEFAULT_SERVER_URL = "https://contacts.icloud.com/"
_ALLOWED_ICLOUD_CARDDAV_HOSTS = {"contacts.icloud.com", "contacts.icloud.com.cn"}
_DEFAULT_MAX_CONTACTS = 10_000
_MAX_CONTACT_LIMIT = 100_000
_PREVIEW_CONTACT_LIMIT = 10
_TIMEOUT_SECONDS = 30.0
_USER_AGENT = "LodgeConnectorBot/1.0 (+https://lodgelabs.ai)"
_DAV_NS = "DAV:"
_CARD_NS = "urn:ietf:params:xml:ns:carddav"
_CS_NS = "http://calendarserver.org/ns/"
_MAX_XML_BYTES = 50 * 1024 * 1024


class ICloudContactsConfigError(ValueError):
    """Operator supplied iCloud Contacts config is invalid."""


class ICloudContactsAuthError(RuntimeError):
    """iCloud rejected the Apple Account credentials."""


@dataclass(frozen=True)
class _AddressBook:
    url: str
    display_name: str
    ctag: str | None = None


@dataclass(frozen=True)
class _CardDavContact:
    href: str
    etag: str | None
    vcard: str


@dataclass(frozen=True)
class _VCardLine:
    group: str
    name: str
    params: dict[str, list[str]]
    value: str


def _parse_required_string(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ICloudContactsConfigError(f"{field_name} is required")
    return value.strip()


def _parse_optional_string(value: Any, *, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ICloudContactsConfigError(f"{field_name} must be a string")
    cleaned = value.strip()
    return cleaned or None


def _parse_bool(value: Any, *, field_name: str, default: bool) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ICloudContactsConfigError(f"{field_name} must be boolean")
    return value


def _parse_max_contacts(value: Any) -> int:
    if isinstance(value, bool):
        raise ICloudContactsConfigError("max_contacts must be an integer")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ICloudContactsConfigError("max_contacts must be an integer") from exc
    if parsed < 1 or parsed > _MAX_CONTACT_LIMIT:
        raise ICloudContactsConfigError(f"max_contacts must be between 1 and {_MAX_CONTACT_LIMIT}")
    return parsed


def _parse_optional_url(value: Any, *, base_url: str, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ICloudContactsConfigError(f"{field_name} must be a URL string")
    cleaned = value.strip()
    if not cleaned:
        return None
    return _normalize_https_url(urljoin(base_url, cleaned), field_name=field_name)


def _normalize_https_url(value: Any, *, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ICloudContactsConfigError(f"{field_name} must be a URL")
    cleaned = value.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ICloudContactsConfigError(f"{field_name} must be an absolute https URL")
    if parsed.username or parsed.password:
        raise ICloudContactsConfigError(f"{field_name} must not include URL credentials")
    if not _is_icloud_carddav_host(parsed.hostname or ""):
        raise ICloudContactsConfigError(f"{field_name} must use an iCloud Contacts CardDAV host")
    normalized = cleaned if cleaned.endswith("/") else f"{cleaned}/"
    return normalized


def _is_icloud_carddav_host(hostname: str) -> bool:
    host = hostname.casefold()
    if host in _ALLOWED_ICLOUD_CARDDAV_HOSTS:
        return True
    return re.fullmatch(r"p\d+-contacts\.icloud\.com(?:\.cn)?", host) is not None
