"""The keys a signed-in public app's tokens are verified with, fetched safely and cached.

A key set at a URL the publisher typed is fetched by the server, so every fetch
goes through the egress guard (``lodge_egress``): https only, every
address and every redirect hop public, the connected peer checked, the body
capped while streaming, and the whole fetch held to a deadline. It runs on the worker
thread that already serves the request, never on the event loop.

Fetched sets are cached per publication and key source for as long as the
provider's ``Cache-Control`` says, held between one minute and one hour. A
token whose ``kid`` is not in the cached set triggers a refetch (the provider
rotated its keys), at most once per :data:`REFETCH_INTERVAL_SECONDS` per key
source, so a stream of tokens with invented key ids costs neither the provider
nor Lodge more than one request per interval. A failed refetch keeps serving
the keys already known. One caller fetches at a time; no other waits for it
(they verify with the keys already known, or are refused while the cache is
cold), so a slow provider holds at most one worker thread.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import lodge_egress
from lodge_egress import is_public_http_url

from backend.modules.public_apps.access import (
    ALLOWED_ALGORITHMS,
    KEY_SOURCE_JWKS,
    KEY_SOURCE_JWKS_URL,
    SignInPolicy,
    public_signing_key,
)
from backend.modules.public_apps.access_values import InvalidPublicAppAccess, https_url

logger = logging.getLogger(__name__)

#: The whole fetch, redirects and body included; one network wait is at most
#: ``_READ_TIMEOUT_SECONDS``, so a fetch never holds its thread much past this.
FETCH_TIMEOUT_SECONDS = 5.0
_READ_TIMEOUT_SECONDS = 2.0
MAX_DOCUMENT_BYTES = 256 * 1024
MIN_TTL_SECONDS = 60.0
DEFAULT_TTL_SECONDS = 600.0
MAX_TTL_SECONDS = 3600.0
#: Least time between two fetches of one key source after the first.
REFETCH_INTERVAL_SECONDS = 30.0
MAX_KEYS = 50
_CACHE_ENTRIES = 1024
_MAX_AGE = re.compile(r"(?:^|,)\s*max-age\s*=\s*\"?([0-9]{1,10})\"?\s*(?:,|$)", re.IGNORECASE)
_HEADERS = {"Accept": "application/json", "User-Agent": "Lodge-PublicApps/1"}

#: Patched by tests; the clock every expiry and rate limit reads.
_monotonic = time.monotonic


class SigningKeysUnavailable(Exception):
    """The key set could not be obtained. The message is safe to show a publisher."""


@dataclass(frozen=True)
class SigningKey:
    kid: str | None
    kty: str
    alg: str | None
    key: Any = field(repr=False)


def _https_public(url: str) -> bool:
    """The egress authorizer: https, and every address the host has is public."""
    return urlsplit(url).scheme == "https" and is_public_http_url(url)


def _ttl(cache_control: str | None) -> float:
    if not cache_control:
        return DEFAULT_TTL_SECONDS
    lowered = cache_control.lower()
    if "no-store" in lowered or "no-cache" in lowered:
        return MIN_TTL_SECONDS
    match = _MAX_AGE.search(cache_control)
    if match is None:
        return DEFAULT_TTL_SECONDS
    return min(max(float(match.group(1)), MIN_TTL_SECONDS), MAX_TTL_SECONDS)


def fetch_json(url: str) -> tuple[Any, float]:
    """A JSON document at a public https URL and how long it may be cached."""

    try:
        result = lodge_egress.fetch(
            url,
            authorizer=_https_public,
            headers=_HEADERS,
            timeout_seconds=_READ_TIMEOUT_SECONDS,
            deadline_seconds=FETCH_TIMEOUT_SECONDS,
            max_bytes=MAX_DOCUMENT_BYTES,
        )
    except lodge_egress.EgressError as exc:
        raise SigningKeysUnavailable(f"Lodge will not fetch {url}: {exc}") from exc
    except Exception as exc:  # httpx transport and timeout failures
        raise SigningKeysUnavailable(f"{url} could not be reached.") from exc
    if result.status != 200:
        raise SigningKeysUnavailable(f"{url} answered HTTP {result.status}.")
    if result.truncated:
        raise SigningKeysUnavailable(f"{url} is larger than {MAX_DOCUMENT_BYTES} bytes.")
    try:
        document = json.loads(result.body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise SigningKeysUnavailable(f"{url} did not return JSON.") from exc
    return document, _ttl(result.headers.get("cache-control"))


def usable_keys(document: Any) -> tuple[SigningKey, ...]:
    """The public signing keys of a fetched JWKS; any other key in it is skipped.

    A provider's set may also hold keys Lodge does not verify with (encryption
    keys, curves outside the allowlist); those are ignored rather than failing
    the whole set. A key with private members is never used.
    """

    if not isinstance(document, dict) or not isinstance(document.get("keys"), list):
        raise SigningKeysUnavailable('The key set is not a JWKS object ({"keys": [...]}).')
    keys = []
    for jwk in document["keys"][:MAX_KEYS]:
        try:
            key = public_signing_key(jwk)
        except InvalidPublicAppAccess:
            continue
        keys.append(SigningKey(kid=jwk.get("kid"), kty=jwk["kty"], alg=jwk.get("alg"), key=key))
    if not keys:
        raise SigningKeysUnavailable("The key set holds no usable public signing key.")
    return tuple(keys)


@dataclass(frozen=True)
class DiscoveredSettings:
    jwks_url: str
    algorithms: tuple[str, ...]


def discover_openid_configuration(issuer: str, discovery_url: str) -> DiscoveredSettings:
    """``jwks_uri`` and signing algorithms from an issuer's discovery document.

    The document's ``issuer`` must equal the configured issuer exactly, as
    OpenID Connect Discovery requires, so a document served for another issuer
    cannot supply keys.
    """

    document, _ttl_seconds = fetch_json(discovery_url)
    if not isinstance(document, dict):
        raise SigningKeysUnavailable("The discovery document is not a JSON object.")
    if document.get("issuer") != issuer:
        raise SigningKeysUnavailable(
            "The discovery document names a different issuer "
            f"({document.get('issuer')!r}); it must be exactly {issuer!r}."
        )
    try:
        jwks_url = https_url(document.get("jwks_uri"), field="jwks_uri")
    except InvalidPublicAppAccess as exc:
        raise SigningKeysUnavailable(f"The discovery document's {exc}") from exc
    advertised = document.get("id_token_signing_alg_values_supported")
    algorithms = tuple(
        alg
        for alg in (advertised if isinstance(advertised, list) else [])
        if alg in ALLOWED_ALGORITHMS
    )
    return DiscoveredSettings(jwks_url=jwks_url, algorithms=algorithms or ("RS256",))


@dataclass
class _Entry:
    lock: threading.Lock = field(default_factory=threading.Lock)
    keys: tuple[SigningKey, ...] = ()
    expires_at: float = 0.0
    #: When a fetch was last attempted; 0 before the first.
    attempted_at: float = 0.0


class _KeyCache:
    """Key sets by (publication, key source fingerprint), least recently used out."""

    def __init__(self, capacity: int) -> None:
        self._capacity = capacity
        self._entries: OrderedDict[tuple[str, str], _Entry] = OrderedDict()
        self._lock = threading.Lock()

    def entry(self, key: tuple[str, str]) -> _Entry:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                entry = self._entries[key] = _Entry()
                while len(self._entries) > self._capacity:
                    self._entries.popitem(last=False)
            else:
                self._entries.move_to_end(key)
            return entry

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


_cache = _KeyCache(_CACHE_ENTRIES)


def clear_cache() -> None:
    _cache.clear()


def _has(keys: tuple[SigningKey, ...], kid: str | None) -> bool:
    return kid is None or any(key.kid == kid for key in keys)


def _refresh(entry: _Entry, url: str, now: float) -> None:
    entry.attempted_at = now
    try:
        document, ttl = fetch_json(url)
        entry.keys = usable_keys(document)
        entry.expires_at = now + ttl
    except SigningKeysUnavailable as exc:
        # Known keys keep serving; the next attempt waits out the interval.
        logger.warning("public app signing keys refresh failed: %s", exc)
        if not entry.keys:
            raise


def signing_keys(policy: SignInPolicy, *, scope: str, kid: str | None) -> tuple[SigningKey, ...]:
    """The keys to verify a token with ``kid`` (``None`` when it names none).

    ``scope`` keeps one publication's cache apart from another's even when they
    share a key source.
    """

    entry = _cache.entry((scope, policy.key_source_fingerprint))
    if policy.key_source == KEY_SOURCE_JWKS:
        # Pasted keys never change under one fingerprint: parse them once.
        if not entry.keys:
            entry.keys = usable_keys(policy.jwks)
        return entry.keys
    if policy.key_source != KEY_SOURCE_JWKS_URL or policy.jwks_url is None:
        raise SigningKeysUnavailable("This policy has no key set.")
    now = _monotonic()
    if entry.keys and now < entry.expires_at and _has(entry.keys, kid):
        return entry.keys
    if entry.attempted_at and now - entry.attempted_at < REFETCH_INTERVAL_SECONDS:
        if entry.keys:
            return entry.keys
        raise SigningKeysUnavailable("The key set is unavailable; retrying shortly.")
    # No caller ever waits on another's fetch: one fetches, the rest verify with
    # the keys already known, or (cache still cold) are refused at once rather
    # than parking a worker thread behind a slow provider.
    if not entry.lock.acquire(blocking=False):
        if entry.keys:
            return entry.keys
        raise SigningKeysUnavailable("The key set is still being fetched.")
    try:
        # Another caller may have fetched while this one waited.
        if entry.attempted_at < now:
            _refresh(entry, policy.jwks_url, _monotonic())
        return entry.keys
    finally:
        entry.lock.release()


__all__ = [
    "FETCH_TIMEOUT_SECONDS",
    "MAX_DOCUMENT_BYTES",
    "REFETCH_INTERVAL_SECONDS",
    "DiscoveredSettings",
    "SigningKey",
    "SigningKeysUnavailable",
    "clear_cache",
    "discover_openid_configuration",
    "fetch_json",
    "signing_keys",
    "usable_keys",
]
