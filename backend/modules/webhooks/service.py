"""Webhook subscription lifecycle + event-pattern matcher."""

from __future__ import annotations

import fnmatch
import ipaddress
import logging
import secrets
import uuid
from typing import Optional
from urllib.parse import urlparse

from sqlalchemy import or_
from sqlmodel import Session, select

from backend.config import settings
from backend.core.connectors.security.crypto import decrypt_credentials, encrypt_credentials
from backend.models.communications.webhook_subscriptions import WebhookSubscription

# 256-bit URL-safe random token. ~43 chars after base64; well
# above the 16-char minimum the create/update path enforces and
# strong enough that an attacker observing one HMAC-signed
# payload can't feasibly brute-force the signing key.
_ROTATED_SECRET_BYTES = 32

logger = logging.getLogger(__name__)


class SubscriptionNotFoundError(LookupError):
    """Raised by get/update/delete when the row doesn't exist
    (or doesn't belong to the caller if the caller scopes by
    user_id). Endpoint layer translates to 404 rather than 403
    so the endpoint doesn't double as a subscription-existence
    oracle."""


class DuplicateSubscriptionError(ValueError):
    """Raised when a (user_id, url, event_patterns) tuple would
    produce a second identical subscription. We reject rather
    than silently dedup because a duplicate means the caller
    made a mistake — they should reuse the existing row."""


class InvalidUrlError(ValueError):
    """Raised when the target URL fails validation at the
    service boundary. Endpoint layer returns 422."""


class InvalidPatternError(ValueError):
    """Raised when an event-pattern string is malformed —
    specifically empty, non-string, or containing control
    characters that would confuse ``fnmatchcase``."""


# Allowlist of URL schemes. ``http`` retained for localhost /
# internal-network operators; production deployments typically
# want to add a policy layer on top (e.g. "must be https unless
# host is loopback"). We keep the model column free-form so the
# future stricter policy can be added at the write boundary
# without a migration.
_ALLOWED_SCHEMES = frozenset({"http", "https"})

# Max length of an individual event-pattern string. Patterns are
# fnmatch globs; a 256-char pattern is pathological.
_PATTERN_MAX_LEN = 256


def _validate_url(url: str) -> None:
    if not isinstance(url, str) or not url:
        raise InvalidUrlError("url must be a non-empty string")
    if len(url) > 2048:
        raise InvalidUrlError(f"url length {len(url)} exceeds max 2048")
    parsed = urlparse(url)
    if parsed.scheme not in _ALLOWED_SCHEMES:
        raise InvalidUrlError(f"url scheme must be http or https, got {parsed.scheme!r}")
    if not parsed.hostname:
        raise InvalidUrlError("url must include a host")
    # Reject CR/LF in the URL — defense-in-depth against header-
    # injection at the delivery layer.
    for bad in ("\r", "\n", "\x00"):
        if bad in url:
            raise InvalidUrlError(f"url must not contain control char {bad!r}")

    # SSRF guard for IP literals: reject URLs whose hostname is
    # itself a private / loopback / link-local IP (e.g.
    # ``http://169.254.169.254/latest/meta-data/`` = AWS IMDS,
    # ``http://10.0.0.1/`` = internal services). Dev escape hatch
    # when ``settings.debug`` is truthy: allow loopback literals
    # so local test-fixture servers work.
    #
    # **DNS rebinding is handled at send time, NOT here**: the
    # delivery worker must re-resolve the hostname and
    # refuse private IPs before POSTing. Resolving at register
    # time would create a TOCTOU window + require network at
    # test time. We guard IP literals only — DNS names pass
    # through with the contract that the delivery worker closes the hole.
    try:
        addr = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        # Not an IP literal (hostname is a DNS name) — defer to
        # the delivery-time resolver. No further check needed
        # here for non-literal hosts.
        return
    if addr.is_private or addr.is_loopback or addr.is_link_local:
        if settings.debug and addr.is_loopback:
            return
        raise InvalidUrlError(
            f"url host is a private/loopback/link-local address ({addr}); public HTTPS URLs only"
        )


def encrypt_secret(plaintext: str) -> str:
    """Wrap a webhook signing secret for storage via the existing
    Fernet helper. The delivery worker will
    :func:`decrypt_secret` before signing each payload — the DB
    never sees plaintext at rest. Matches the connector-credentials
    pattern so a single rotation of ``LODGE_SECRET_KEY`` unwinds
    both stores."""
    return encrypt_credentials({"secret": plaintext})


def decrypt_secret(encrypted: str) -> str:
    """Reverse of :func:`encrypt_secret`. Used by the delivery
    worker at sign time; admin CRUD never needs this
    path since the Read model omits ``secret`` entirely."""
    return decrypt_credentials(encrypted)["secret"]


def _validate_patterns(patterns: list[str]) -> None:
    if not isinstance(patterns, list) or not patterns:
        raise InvalidPatternError("event_patterns must be a non-empty list")
    for p in patterns:
        if not isinstance(p, str):
            raise InvalidPatternError(
                f"event_patterns entries must be strings, got {type(p).__name__}"
            )
        if not p:
            raise InvalidPatternError("event_patterns entries must be non-empty")
        if len(p) > _PATTERN_MAX_LEN:
            raise InvalidPatternError(
                f"event_pattern length {len(p)} exceeds max {_PATTERN_MAX_LEN}"
            )
        # CR/LF in a pattern would desync the fnmatch input vs
        # the verb log. Defensive reject.
        for bad in ("\r", "\n", "\x00"):
            if bad in p:
                raise InvalidPatternError(f"event_pattern must not contain control char {bad!r}")


def verb_matches_patterns(verb: str, patterns: list[str]) -> bool:
    """Return True if ``verb`` matches any pattern. Uses
    :func:`fnmatch.fnmatchcase` (case-sensitive on every
    platform, unlike plain ``fnmatch`` which is case-insensitive
    on Windows/macOS file-system configs) so matching is
    deterministic across deployment environments."""
    if not isinstance(verb, str) or not verb:
        return False
    for pattern in patterns:
        if fnmatch.fnmatchcase(verb, pattern):
            return True
    return False


def create_subscription(
    session: Session,
    *,
    user_id: uuid.UUID,
    name: str,
    url: str,
    secret: str,
    event_patterns: list[str],
    project_id: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
    enabled: bool = True,
) -> WebhookSubscription:
    """Register a new subscription. Caller owns the transaction
    commit.

    Raises :class:`DuplicateSubscriptionError` on an exact
    (user_id, url, event_patterns) match — duplicates usually
    mean the caller forgot they already registered it, and the
    existing row is more discoverable via list than via a
    silent-noop create.
    """
    _validate_url(url)
    _validate_patterns(event_patterns)
    if not secret or len(secret) < 16:
        raise ValueError("secret must be at least 16 chars")

    # Canonicalize: sorted + deduplicated so ``["asset.*", "asset.*"]``
    # doesn't produce double-delivery on matching events, and
    # ``["a","b"]`` dedups against ``["b","a"]`` at create time.
    canonical_patterns = sorted(set(event_patterns))

    stmt = select(WebhookSubscription).where(
        WebhookSubscription.user_id == user_id,
        WebhookSubscription.url == url,
    )
    existing_by_url = list(session.scalars(stmt).all())
    for existing in existing_by_url:
        existing_canon = sorted(set(existing.event_patterns or []))
        if existing_canon == canonical_patterns:
            raise DuplicateSubscriptionError("Subscription already exists for this URL + patterns")

    row = WebhookSubscription(
        user_id=user_id,
        project_id=project_id,
        # NULL tenant_id marks a deployment-level subscription,
        # created only by a caller with no ambient tenant.
        tenant_id=tenant_id,
        name=name,
        url=url,
        # Encrypt the signing secret at rest via the existing
        # connector-credentials Fernet helper. Only the delivery
        # worker unwraps via ``decrypt_secret`` before
        # signing a payload; admin CRUD never surfaces plaintext
        # after this call returns.
        secret=encrypt_secret(secret),
        event_patterns=canonical_patterns,
        enabled=enabled,
    )
    session.add(row)
    session.flush()
    return row


def get_subscription(
    session: Session,
    *,
    subscription_id: uuid.UUID,
    user_id: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> WebhookSubscription:
    """Fetch a subscription by id. ``user_id`` scopes to a
    single owner (caller pattern for self-serve endpoints);
    ``tenant_id`` confines the lookup to one tenant's rows, so a
    tenant-scoped admin never resolves another tenant's subscription
    or a deployment-level (NULL-tenant) one. System admins pass
    ``None`` for both to look up any row."""
    stmt = select(WebhookSubscription).where(WebhookSubscription.id == subscription_id)
    if user_id is not None:
        stmt = stmt.where(WebhookSubscription.user_id == user_id)
    if tenant_id is not None:
        stmt = stmt.where(WebhookSubscription.tenant_id == tenant_id)
    row = session.scalars(stmt).first()
    if row is None:
        raise SubscriptionNotFoundError(f"webhook subscription {subscription_id} not found")
    return row


def update_subscription(
    session: Session,
    *,
    subscription_id: uuid.UUID,
    user_id: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
    name: Optional[str] = None,
    url: Optional[str] = None,
    secret: Optional[str] = None,
    event_patterns: Optional[list[str]] = None,
    enabled: Optional[bool] = None,
) -> WebhookSubscription:
    """Partial update. Fields with value ``None`` are left
    unchanged."""
    row = get_subscription(
        session, subscription_id=subscription_id, user_id=user_id, tenant_id=tenant_id
    )
    if name is not None:
        row.name = name
    if url is not None:
        _validate_url(url)
        row.url = url
    if secret is not None:
        if len(secret) < 16:
            raise ValueError("secret must be at least 16 chars")
        # Same encryption path as create — DB never holds the
        # plaintext signing secret at rest.
        row.secret = encrypt_secret(secret)
    if event_patterns is not None:
        _validate_patterns(event_patterns)
        # Canonicalize on update too — an operator rewriting the
        # patterns list shouldn't end up with duplicates in the
        # stored representation.
        row.event_patterns = sorted(set(event_patterns))
    if enabled is not None:
        row.enabled = enabled
    session.add(row)
    session.flush()
    return row


def rotate_secret(
    session: Session,
    *,
    subscription_id: uuid.UUID,
    user_id: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> str:
    """Mint a fresh signing secret for an existing subscription
    and return the plaintext **exactly once**. The encrypted form
    replaces ``secret`` on the row in the same call; subsequent
    deliveries sign with the new secret immediately.

    SOC2 / PCI-aligned credential hygiene: rotation without
    recreating the subscription means receivers stay subscribed,
    delivery history is preserved, and the operator gets a one-
    time visible plaintext to ship to the receiver out-of-band.

    The plaintext is 256 bits of CSPRNG output (matches the
    api-keys rotation strength). Caller owns the transaction
    commit. Raises :class:`SubscriptionNotFoundError` for
    missing / cross-owner targets — matches the rest of the
    module's anti-enumeration posture.

    Concurrency: the lookup uses ``SELECT FOR UPDATE`` so two
    simultaneous rotation calls on the same subscription
    serialize. Without it both callers would read the same row,
    both write a fresh ciphertext, and the second commit would
    win — the first caller's returned plaintext would never
    match any on-disk encrypted form, silently orphaning a
    secret the operator thinks they distributed to a receiver.

    Tenant scope: ``tenant_id`` confines the lookup to one tenant's
    rows, matching :func:`get_subscription`; a row in another tenant
    (or a deployment-level NULL-tenant row) raises
    :class:`SubscriptionNotFoundError`.
    """
    stmt = (
        select(WebhookSubscription)
        .where(WebhookSubscription.id == subscription_id)
        .with_for_update()
    )
    if user_id is not None:
        stmt = stmt.where(WebhookSubscription.user_id == user_id)
    if tenant_id is not None:
        stmt = stmt.where(WebhookSubscription.tenant_id == tenant_id)
    row = session.scalars(stmt).first()
    if row is None:
        raise SubscriptionNotFoundError(f"webhook subscription {subscription_id} not found")
    plaintext = secrets.token_urlsafe(_ROTATED_SECRET_BYTES)
    row.secret = encrypt_secret(plaintext)
    session.add(row)
    session.flush()
    return plaintext


def delete_subscription(
    session: Session,
    *,
    subscription_id: uuid.UUID,
    user_id: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> None:
    """Permanently remove a subscription. Caller owns the commit.
    Raises :class:`SubscriptionNotFoundError` on missing/cross-
    owner so the endpoint 404s rather than 204-ing silently."""
    row = get_subscription(
        session, subscription_id=subscription_id, user_id=user_id, tenant_id=tenant_id
    )
    session.delete(row)
    session.flush()


def list_subscriptions(
    session: Session,
    *,
    user_id: Optional[uuid.UUID] = None,
    project_id: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
    enabled_only: bool = False,
) -> list[WebhookSubscription]:
    """Return subscriptions matching the filter. All filter
    params are AND-joined; ``None`` means "don't filter on
    that dimension". A tenant-scoped caller passes ``tenant_id`` so
    only that tenant's rows come back (deployment-level NULL-tenant
    rows are excluded)."""
    stmt = select(WebhookSubscription).order_by(WebhookSubscription.created_at.desc())
    if user_id is not None:
        stmt = stmt.where(WebhookSubscription.user_id == user_id)
    if project_id is not None:
        stmt = stmt.where(WebhookSubscription.project_id == project_id)
    if tenant_id is not None:
        stmt = stmt.where(WebhookSubscription.tenant_id == tenant_id)
    if enabled_only:
        stmt = stmt.where(WebhookSubscription.enabled.is_(True))
    return list(session.scalars(stmt).all())


def subscriptions_for_event(
    session: Session,
    *,
    verb: str,
    project_id: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[WebhookSubscription]:
    """Return every enabled subscription that should fire for
    ``verb``. Scope: matches subs where ``project_id`` is NULL
    (tenant-wide) OR equals the event's project. Matching is
    in-Python because fnmatch globs don't translate cleanly to
    SQL; tenant + enabled + project-scope predicates narrow the
    candidate set first."""
    stmt = select(WebhookSubscription).where(WebhookSubscription.enabled.is_(True))
    if tenant_id is not None:
        stmt = stmt.where(
            or_(
                WebhookSubscription.tenant_id.is_(None),
                WebhookSubscription.tenant_id == tenant_id,
            )
        )
    else:
        # Fail closed. An event carrying no tenant -- a legacy NULL-tenant row,
        # or anything emitted from a background sweep where there is no ambient
        # tenant -- previously matched with no tenant predicate at all, so it
        # was offered to every tenant's subscriptions. Restricting to
        # tenant-less subscriptions keeps an unattributed event from crossing a
        # tenant boundary; the previous behavior silently made "unknown tenant"
        # mean "every tenant".
        stmt = stmt.where(WebhookSubscription.tenant_id.is_(None))
    candidates = list(session.scalars(stmt).all())
    matched: list[WebhookSubscription] = []
    for sub in candidates:
        # Project scope: NULL = tenant-wide (always matches);
        # non-NULL = must equal the event's project.
        if sub.project_id is not None and sub.project_id != project_id:
            continue
        if verb_matches_patterns(verb, list(sub.event_patterns or [])):
            matched.append(sub)
    return matched
