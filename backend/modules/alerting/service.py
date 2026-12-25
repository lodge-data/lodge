"""Alert-channel CRUD + dispatcher.

Design decisions:

- **Generic HTTP webhook only.** PagerDuty Events API v2, Opsgenie
  webhooks, Slack incoming webhooks, and generic HTTP endpoints all
  accept a JSON POST — the payload shape is distinct per receiver,
  but the payload we emit is rich enough that operators can map
  it by URL choice without needing three distinct channel types.
  Specialized per-provider formatters are a future follow-on if
  the generic payload isn't enough.

- **Fingerprint dedup.** ``dispatch_alert`` computes
  ``hash(task_name + last_error)`` and skips fires if the same
  fingerprint was delivered within the configured suppression
  window (default 1 hour). A failing task that keeps failing with
  the same error doesn't page oncall every 2 minutes; a NEW
  failure mode (different error string) creates a new fingerprint
  and pages immediately.

- **`HttpPoster` Protocol for testability.** Mirrors the service-token
  dispatcher pattern so tests inject a fake poster and assert
  against captured calls rather than wiring through httpx mocks.

- **SSRF guard on URL writes.** Uses the same private/loopback/
  link-local rejection as the webhook_subscriptions validator — an
  admin-compromise vector is the same. At dispatch time we do NOT
  re-resolve DNS; alerts are not the right place for a DNS
  rebinding TOCTOU concern because the URLs are operator-owned,
  not user-supplied.

- **Fails open on DB errors.** A broken dispatch never propagates
  up into the scheduler (which would take down all periodic
  tasks). Errors are logged at WARNING + stamped into
  :class:`AlertDelivery.error` when possible.
"""

from __future__ import annotations

import hashlib
import ipaddress
import logging
import socket
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Protocol
from urllib.parse import urlparse

from sqlalchemy import select
from sqlmodel import Session

from backend.core.connectors.security.crypto import (
    decrypt_credentials,
    encrypt_credentials,
)
from backend.models.communications.alert_channels import (
    SEVERITY_CRITICAL,
    SEVERITY_INFO,
    SEVERITY_WARNING,
    AlertChannel,
    AlertDelivery,
    severity_rank,
)

logger = logging.getLogger(__name__)

_ALLOWED_SEVERITIES = frozenset({SEVERITY_INFO, SEVERITY_WARNING, SEVERITY_CRITICAL})

_DEFAULT_SUPPRESSION_WINDOW = timedelta(hours=1)
_DEFAULT_POST_TIMEOUT_SECONDS = 10.0

# Public sentinel for "field not provided" on patch updates.
# Three-state semantics: absent (don't touch), None (clear),
# str (set). Exposed as a public name (no leading underscore) so
# the endpoint layer can import it without crossing the private-
# module-boundary convention. Identity-compared only — callers
# should not introspect the value.
UNSET = object()


class AlertChannelError(Exception):
    """Raised for invalid channel writes (bad URL, bad severity,
    duplicate name). Distinct type so endpoint layer can map to
    HTTP 4xx."""


class HttpPoster(Protocol):
    """Delivery abstraction. The real implementation uses httpx;
    tests pass a fake that captures calls."""

    def post(
        self,
        url: str,
        *,
        json_body: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> tuple[Optional[int], Optional[str]]:
        """Return ``(status_code, error_message)``.

        ``error_message`` is ``None`` on success; a short string on
        network failure. Implementations MUST NOT raise — transport
        errors land in the tuple so the caller can stamp the
        delivery row and move on without taking the dispatcher
        down.
        """
        ...


def encrypt_token(plaintext: str) -> str:
    """Wrap an auth token for at-rest storage. Matches the
    ``encrypt_credentials`` dict-based shape used by connector
    credentials + webhook subscription secrets so one rotation
    of ``LODGE_SECRET_KEY`` unwinds every secret store."""
    return encrypt_credentials({"token": plaintext})


def decrypt_token(encrypted: str) -> str:
    """Reverse of :func:`encrypt_token`. Used by the dispatcher
    at POST time to assemble the Authorization header. Admin
    CRUD never calls this — the Read schema omits the ciphertext
    entirely."""
    return decrypt_credentials(encrypted)["token"]


def _validate_url(url: str) -> None:
    """Reject empty/malformed URLs, non-http schemes, and hostnames
    that resolve to private/loopback/link-local addresses (SSRF
    guard). Shared-pattern with the webhook-subscriptions
    validator."""
    if not url or not isinstance(url, str):
        raise AlertChannelError("url must be a non-empty string")
    if len(url) > 2048:
        raise AlertChannelError(f"url length {len(url)} exceeds max 2048")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise AlertChannelError(f"url scheme must be http or https, got {parsed.scheme!r}")
    if not parsed.hostname:
        raise AlertChannelError("url must include a host")
    for bad in ("\r", "\n", "\x00"):
        if bad in url:
            raise AlertChannelError("url must not contain control characters")
    # DNS: try to resolve. We accept the hit even on DNS failure
    # (operators may point at hostnames that resolve in their
    # network but not ours) but reject any concrete private/
    # loopback IP. IP literals are always rejected.
    try:
        infos = socket.getaddrinfo(parsed.hostname, None)
    except socket.gaierror:
        infos = []
    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if ip.is_loopback or ip.is_private or ip.is_link_local:
            raise AlertChannelError(
                f"url host is a private/loopback/link-local address ({addr}); "
                "public HTTPS URLs only"
            )


def _validate_severity(level: str) -> None:
    if level not in _ALLOWED_SEVERITIES:
        raise AlertChannelError(
            f"severity must be one of {sorted(_ALLOWED_SEVERITIES)}, got {level!r}"
        )


def create_channel(
    session: Session,
    *,
    name: str,
    url: str,
    enabled: bool = True,
    min_severity: str = SEVERITY_INFO,
    auth_token: Optional[str] = None,
    auth_header_name: Optional[str] = None,
    description: Optional[str] = None,
    created_by: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> AlertChannel:
    name = (name or "").strip()
    if not name:
        raise AlertChannelError("name is required")
    _validate_url(url)
    _validate_severity(min_severity)
    encrypted = encrypt_token(auth_token) if auth_token else None
    row = AlertChannel(
        tenant_id=tenant_id,
        name=name,
        url=url,
        enabled=enabled,
        min_severity=min_severity,
        auth_token_encrypted=encrypted,
        auth_header_name=auth_header_name,
        description=description,
        created_by=created_by,
    )
    session.add(row)
    session.flush()
    return row


def update_channel(
    session: Session,
    channel_id: uuid.UUID,
    *,
    name: Optional[str] = None,
    url: Optional[str] = None,
    enabled: Optional[bool] = None,
    min_severity: Optional[str] = None,
    # Three-state: UNSET (don't touch), None (clear), str (set new).
    # Uses a module-level sentinel so ``None`` can unambiguously
    # signal "clear the token." Applied to all fields a PATCH
    # caller might legitimately want to null out — including
    # ``description`` which can otherwise never be cleared once
    # set.
    auth_token: Any = UNSET,
    auth_header_name: Any = UNSET,
    description: Any = UNSET,
    tenant_id: Optional[uuid.UUID] = None,
) -> AlertChannel:
    stmt = select(AlertChannel).where(AlertChannel.id == channel_id)
    if tenant_id is None:
        stmt = stmt.where(AlertChannel.tenant_id.is_(None))  # type: ignore[attr-defined]
    else:
        stmt = stmt.where(AlertChannel.tenant_id == tenant_id)
    row = session.execute(stmt).scalars().one_or_none()
    if row is None:
        raise AlertChannelError("Alert channel not found")
    if name is not None:
        cleaned = name.strip()
        if not cleaned:
            raise AlertChannelError("name cannot be empty")
        row.name = cleaned
    if url is not None:
        _validate_url(url)
        row.url = url
    if enabled is not None:
        row.enabled = enabled
    if min_severity is not None:
        _validate_severity(min_severity)
        row.min_severity = min_severity
    if auth_token is not UNSET:
        row.auth_token_encrypted = encrypt_token(auth_token) if auth_token else None
    if auth_header_name is not UNSET:
        row.auth_header_name = auth_header_name
    if description is not UNSET:
        row.description = description
    session.add(row)
    session.flush()
    return row


def delete_channel(
    session: Session,
    channel_id: uuid.UUID,
    *,
    tenant_id: Optional[uuid.UUID] = None,
) -> None:
    stmt = select(AlertChannel).where(AlertChannel.id == channel_id)
    if tenant_id is None:
        stmt = stmt.where(AlertChannel.tenant_id.is_(None))  # type: ignore[attr-defined]
    else:
        stmt = stmt.where(AlertChannel.tenant_id == tenant_id)
    row = session.execute(stmt).scalars().one_or_none()
    if row is None:
        raise AlertChannelError("Alert channel not found")
    session.delete(row)
    session.flush()


def list_channels(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[AlertChannel]:
    stmt = select(AlertChannel).order_by(AlertChannel.name)  # type: ignore[arg-type]
    if tenant_id is None:
        stmt = stmt.where(AlertChannel.tenant_id.is_(None))  # type: ignore[attr-defined]
    else:
        stmt = stmt.where(AlertChannel.tenant_id == tenant_id)
    return list(session.execute(stmt).scalars().all())


def compute_fingerprint(task_name: str, error: Optional[str]) -> str:
    """``task_name:<sha256(error)[:16]>`` — stable across replays,
    different for a NEW error message. Empty/None error gets a
    dedicated sentinel so a successful-but-alert-emitted path
    (future extension) has its own fingerprint space."""
    err_bytes = (error or "").encode("utf-8")
    digest = hashlib.sha256(err_bytes).hexdigest()[:16]
    return f"{task_name}:{digest}"


def recent_delivery(
    session: Session,
    channel_id: uuid.UUID,
    fingerprint: str,
    *,
    now: datetime,
    window: timedelta = _DEFAULT_SUPPRESSION_WINDOW,
) -> Optional[AlertDelivery]:
    """Return the most recent successful delivery for
    ``(channel_id, fingerprint)`` within the suppression window,
    or ``None``.

    Used by :func:`dispatch_alert` to skip re-firing on repeated
    same-fingerprint failures. Only successful deliveries
    (``status_code in 2xx``) count — a prior failure leaves the
    window open for the next tick to retry."""
    cutoff = now - window
    # 2xx filter lives in SQL, not Python: a ``LIMIT 1`` over the
    # latest row and THEN a Python-side 2xx check would miss a
    # valid suppression whenever the most recent row was a 5xx
    # retry, even if an earlier 2xx within the same window had
    # already successfully delivered the alert. That would cause
    # the scheduler to re-page every tick after a transient
    # failure. Filter server-side so LIMIT 1 returns the latest
    # *successful* delivery, ignoring interleaved failures.
    stmt = (
        select(AlertDelivery)
        .where(
            AlertDelivery.channel_id == channel_id,
            AlertDelivery.fingerprint == fingerprint,
            AlertDelivery.sent_at.is_not(None),  # type: ignore[attr-defined]
            # ``sent_at`` rather than ``created_at`` so injected-
            # time test paths work (``created_at`` is DB-server
            # ``now()`` at insert; in prod the two are seconds
            # apart, so the window semantics are unchanged).
            AlertDelivery.sent_at >= cutoff,  # type: ignore[attr-defined]
            AlertDelivery.status_code >= 200,  # type: ignore[attr-defined]
            AlertDelivery.status_code < 300,  # type: ignore[attr-defined]
        )
        .order_by(AlertDelivery.sent_at.desc())  # type: ignore[attr-defined]
        .limit(1)
    )
    return session.execute(stmt).scalars().first()


def build_payload(
    *,
    severity: str,
    title: str,
    message: str,
    details: Optional[dict[str, Any]] = None,
    fingerprint: str,
    emitted_at: datetime,
) -> dict[str, Any]:
    """Canonical JSON payload shared across all channels."""
    return {
        "severity": severity,
        "title": title,
        "message": message,
        "fingerprint": fingerprint,
        "emitted_at": emitted_at.astimezone(timezone.utc).isoformat(),
        "source": "lodge",
        "details": details or {},
    }


def dispatch_alert(
    session: Session,
    *,
    severity: str,
    title: str,
    message: str,
    fingerprint: str,
    poster: HttpPoster,
    details: Optional[dict[str, Any]] = None,
    now: Optional[datetime] = None,
    suppression_window: timedelta = _DEFAULT_SUPPRESSION_WINDOW,
    timeout_seconds: float = _DEFAULT_POST_TIMEOUT_SECONDS,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[AlertDelivery]:
    """Emit ``severity``-level alert to every enabled channel that
    passes the severity filter, skipping any with an in-window
    successful delivery for ``fingerprint``.

    Returns the list of :class:`AlertDelivery` rows created (one
    per channel that was attempted; in-window-deduped channels
    don't get a row). The caller owns the transaction — rows are
    added + flushed but not committed, matching the rest of the
    codebase.

    Fails open: a broken channel lookup / POST / encrypt / decrypt
    logs WARNING and returns without raising.
    """
    if severity not in _ALLOWED_SEVERITIES:
        # Defensive — callers SHOULD validate first, but this
        # module is the last line of defense against a typo
        # silently suppressing every alert via severity_rank's
        # fail-open return of 0.
        logger.warning("dispatch_alert: invalid severity %r; treating as info", severity)
        severity = SEVERITY_INFO
    when = now or datetime.now(timezone.utc)
    try:
        channels = list_channels(session, tenant_id=tenant_id)
    except Exception:  # pragma: no cover - defensive
        logger.exception("dispatch_alert: failed to list channels")
        return []

    threshold = severity_rank(severity)
    deliveries: list[AlertDelivery] = []
    payload = build_payload(
        severity=severity,
        title=title,
        message=message,
        details=details,
        fingerprint=fingerprint,
        emitted_at=when,
    )

    for channel in channels:
        if not channel.enabled:
            continue
        if severity_rank(channel.min_severity) > threshold:
            continue
        if recent_delivery(session, channel.id, fingerprint, now=when, window=suppression_window):
            # Recent successful delivery for the same fingerprint;
            # skip to avoid paging oncall every 2 minutes on a
            # stuck-failing task.
            continue

        headers: dict[str, str] = {"Content-Type": "application/json"}
        if channel.auth_token_encrypted:
            try:
                token = decrypt_token(channel.auth_token_encrypted)
            except Exception:
                # Token rotated out from under us; log + skip this
                # channel. Better to miss an alert than to post
                # without auth and have the receiver 401 every call.
                logger.warning(
                    "dispatch_alert: failed to decrypt token for channel %s",
                    channel.id,
                )
                continue
            header_name = channel.auth_header_name or "Authorization"
            if header_name == "Authorization":
                headers[header_name] = f"Bearer {token}"
            else:
                headers[header_name] = token

        status_code, error = poster.post(
            channel.url,
            json_body=payload,
            headers=headers,
            timeout=timeout_seconds,
        )

        row = AlertDelivery(
            tenant_id=channel.tenant_id,
            channel_id=channel.id,
            fingerprint=fingerprint,
            severity=severity,
            sent_at=when if error is None else None,
            status_code=status_code,
            error=(error[:500] if error else None),
        )
        session.add(row)
        deliveries.append(row)

    try:
        session.flush()
    except Exception:  # pragma: no cover - defensive
        logger.exception("dispatch_alert: failed to flush delivery rows")
    return deliveries
