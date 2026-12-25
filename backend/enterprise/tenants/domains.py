"""Custom-domain bindings per tenant.

The unauth ``/api/branding`` endpoint can be routed by ``slug``
query param. This module supersedes that with hostname-based
resolution: when a tenant's login page lives at
``acme.example.com``, the public branding endpoint can resolve
the tenant from the request's ``Host`` header (or
``X-Forwarded-Host`` when behind a reverse proxy) without the
slug being part of the URL.

Validation:
  - Lowercase RFC-1123 hostname shape (alphanumeric labels +
    hyphens, max 63 chars per label, max 253 total).
  - At least one ``.`` (FQDN, not bare hostname) — bare names
    aren't routable on the public DNS and binding ``localhost``
    or ``router`` to a tenant has no production meaning.
  - Reserved TLDs (``.local``, ``.test``, ``.localhost``,
    ``.invalid``, ``.example``) rejected — these can't be
    resolved publicly and an admin who pastes one is almost
    certainly making a typo.
  - ``LODGE_CUSTOM_DOMAINS_ALLOW_LOCAL_TLDS`` admits ``.localhost`` and
    ``.test`` for local end-to-end runs only. Such a name still has to pass
    the DNS TXT challenge, which no public resolver can answer for it, so
    enabling the flag on a public deployment cannot verify anything.
  - A first label of ``ide`` or ``www`` is rejected: the bundled nginx routes
    ``ide.*`` to the isolated editor gateway and ``www.*`` to a canonical-host
    redirect, so such a domain could never serve the app.
  - IP literals (v4 or v6) rejected — Host headers can carry
    raw IPs but binding a tenant to an IP would let a network
    spoofer hijack the resolution by routing the IP at their
    own server. Hostname-only forces DNS to be the trust
    anchor.

Uniqueness:
  - One ``TenantCustomDomain`` row per hostname across the
    entire installation. The DB UniqueConstraint is the source
    of truth; the service-layer pre-check is a friendlier
    error message, the IntegrityError catch is the real guard
    against TOCTOU races.

Resolution:
  - :func:`resolve_domain_by_host` strips port + lowercases +
    rejects IPs/empty before the lookup, so a malformed Host
    header can't reach the DB. Returns ``None`` for unknown
    hostnames; caller maps to 404.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import re
import secrets
import uuid
from datetime import datetime, timezone
from typing import Optional

import dns.exception
import dns.resolver
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.enterprise.tenants.request_host import configured_frontend_origin, forget_cached_hosts
from backend.models.tenants.custom_domains import TenantCustomDomain
from backend.models.tenants.tenants import Tenant

logger = logging.getLogger(__name__)


# RFC-1123 hostname label: 1-63 chars, alphanumeric + hyphen,
# can't start or end with hyphen. Full FQDN: at least two
# labels separated by ``.``, total length <= 253. The leading
# anchored regex matches a single label; the full regex pins
# at least one ``.`` so a bare ``localhost`` doesn't slip in.
_LABEL = r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)"
_HOSTNAME_RE = re.compile(rf"^{_LABEL}(?:\.{_LABEL})+$")
_MAX_HOSTNAME_LENGTH = 253

# TLDs that can't resolve on the public internet. RFC 6761 +
# RFC 2606 reserved names — pasting one means the admin meant
# something else.
_RESERVED_TLDS: frozenset[str] = frozenset(
    {"local", "test", "localhost", "invalid", "example", "internal"}
)
# Reserved names a browser resolves to this machine without DNS
# (``*.localhost``) or that a developer maps locally (``.test``).
_LOCAL_TLDS: frozenset[str] = frozenset({"localhost", "test"})
# First labels the bundled nginx routes away from the app server.
_EDGE_ROUTED_LABELS: frozenset[str] = frozenset({"ide", "www"})
CHALLENGE_RECORD_PREFIX = "_lodge-verify"
_DNS_LOOKUP_TIMEOUT_SECONDS = 5.0
_MAX_TXT_RECORDS = 16
_MAX_TXT_VALUE_BYTES = 1024


class InvalidDomainError(ValueError):
    """Raised when a domain string fails shape / scheme / TLD
    validation. Endpoint maps to 422."""


class DomainCollisionError(ValueError):
    """Raised when a hostname is already bound to another
    tenant. Endpoint maps to 409."""


def _generate_token() -> str:
    return f"lodge-domain-{secrets.token_urlsafe(24)}"


def _normalize_domain(value: str) -> str:
    """Trim + lowercase + strip a single trailing dot. Raises
    :class:`InvalidDomainError` on empty / non-string input."""
    if not isinstance(value, str):
        raise InvalidDomainError("domain must be a string")
    cleaned = value.strip().lower()
    if cleaned.endswith("."):
        # Strip the implicit FQDN trailing dot so storage is
        # canonicalized — ``acme.example.com.`` and
        # ``acme.example.com`` map to the same row.
        cleaned = cleaned[:-1]
    if not cleaned:
        raise InvalidDomainError("domain must not be empty")
    return cleaned


def validate_domain(value: str) -> str:
    """Normalize + validate a domain. Returns the canonical
    storage form. Raises :class:`InvalidDomainError` on any
    rule violation."""
    cleaned = _normalize_domain(value)
    if len(cleaned) > _MAX_HOSTNAME_LENGTH:
        raise InvalidDomainError(f"domain length {len(cleaned)} exceeds {_MAX_HOSTNAME_LENGTH}")
    # IP literals (v4 or v6, with or without zone id / brackets)
    # rejected. ``ipaddress.ip_address`` parses both families.
    # Strip square brackets from a v6 literal that came in a
    # ``[2001:db8::1]:443`` shape — the port already stripped
    # in resolve_tenant_id_by_host but defense-in-depth.
    bare = cleaned[1:-1] if cleaned.startswith("[") and cleaned.endswith("]") else cleaned
    is_ip_literal = False
    try:
        ipaddress.ip_address(bare)
        is_ip_literal = True
    except ValueError:
        pass
    if is_ip_literal:
        # Raise OUTSIDE the try so InvalidDomainError (a
        # ValueError subclass) isn't swallowed by the except.
        raise InvalidDomainError(f"domain {cleaned!r} is an IP literal; bind to a hostname instead")
    if not _HOSTNAME_RE.match(cleaned):
        raise InvalidDomainError(f"domain {cleaned!r} is not a valid RFC-1123 hostname")
    head = cleaned.split(".", 1)[0]
    if head in _EDGE_ROUTED_LABELS:
        raise InvalidDomainError(
            f"domain {cleaned!r} starts with {head}., which Lodge's edge routes "
            "away from the app; use a different subdomain"
        )
    tail = cleaned.rsplit(".", 1)[-1]
    if tail in _LOCAL_TLDS and _local_tlds_allowed():
        return cleaned
    if tail in _RESERVED_TLDS:
        raise InvalidDomainError(
            f"domain {cleaned!r} uses a reserved TLD .{tail} that "
            "cannot resolve on the public internet"
        )
    return cleaned


def _local_tlds_allowed() -> bool:
    from backend.config import settings

    return bool(settings.custom_domains_allow_local_tlds)


def routing_target() -> str | None:
    """The hostname tenants CNAME their custom domain to, or ``None`` if unknown."""
    from urllib.parse import urlsplit

    from backend.config import settings

    configured = settings.custom_domain_routing_target.strip().rstrip(".").lower()
    if configured:
        return configured
    return urlsplit((settings.frontend_url or "").strip()).hostname


def challenge_record_name(domain: str) -> str:
    return f"{CHALLENGE_RECORD_PREFIX}.{validate_domain(domain)}"


def list_domains(session: Session, *, tenant_id: uuid.UUID) -> list[TenantCustomDomain]:
    """All domain rows for a tenant, oldest first."""
    stmt = (
        select(TenantCustomDomain)
        .where(col(TenantCustomDomain.tenant_id) == tenant_id)
        .order_by(col(TenantCustomDomain.created_at).asc())
    )
    return list(session.scalars(stmt))


def add_domain(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    domain: str,
    verified: bool = False,
) -> TenantCustomDomain:
    """Bind a hostname to a tenant. Validates + uniqueness-checks.

    Raises :class:`InvalidDomainError` (422) on shape rejection,
    :class:`DomainCollisionError` (409) when the hostname is
    already bound to another tenant. Idempotent re-add of the
    SAME tenant returns the existing row."""
    canonical = validate_domain(domain)
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.deleted_at is not None:
        raise LookupError(f"tenant {tenant_id} not found")
    existing = session.scalar(
        select(TenantCustomDomain).where(col(TenantCustomDomain.domain) == canonical)
    )
    if existing is not None:
        if existing.tenant_id == tenant_id:
            return existing
        raise DomainCollisionError(f"domain {canonical!r} is already bound to a different tenant")
    row = TenantCustomDomain(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        domain=canonical,
        verification_token=_generate_token(),
        verification_status="verified" if verified else "pending",
        verified_at=datetime.now(timezone.utc) if verified else None,
    )
    session.add(row)
    try:
        session.flush()
    except IntegrityError as exc:
        # TOCTOU: another writer added the same domain between
        # our pre-check + flush. Surface as collision.
        session.rollback()
        raise DomainCollisionError(f"domain {canonical!r} is already bound") from exc
    forget_cached_hosts()
    return row


def _resolve_txt_records(record_name: str) -> list[str]:
    resolver = dns.resolver.Resolver()
    resolver.lifetime = _DNS_LOOKUP_TIMEOUT_SECONDS
    resolver.timeout = _DNS_LOOKUP_TIMEOUT_SECONDS
    answers = resolver.resolve(record_name, "TXT")
    values: list[str] = []
    for rdata in answers:
        if len(values) >= _MAX_TXT_RECORDS:
            break
        joined = b"".join(rdata.strings)[:_MAX_TXT_VALUE_BYTES]
        values.append(joined.decode("utf-8", errors="replace"))
    return values


def check_domain_challenge(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    domain_id: uuid.UUID,
    resolver: Optional[object] = None,
) -> TenantCustomDomain:
    row = session.get(TenantCustomDomain, domain_id)
    if row is None or row.tenant_id != tenant_id:
        raise LookupError("domain not found")

    record_name = challenge_record_name(row.domain)
    now = datetime.now(timezone.utc)
    try:
        if resolver is not None:
            values = list(resolver(record_name))  # type: ignore[operator]
        else:
            values = _resolve_txt_records(record_name)
    except dns.exception.DNSException as exc:
        row.verification_status = "failed"
        row.last_error = type(exc).__name__
        row.last_checked_at = now
        row.verified_at = None
        row.use_for_links = False
        session.add(row)
        session.flush()
        forget_cached_hosts()
        return row

    if row.verification_token in values:
        row.verification_status = "verified"
        row.last_error = None
        row.verified_at = now
    else:
        row.verification_status = "failed"
        row.last_error = "TokenMismatch"
        row.verified_at = None
        row.use_for_links = False
    row.last_checked_at = now
    session.add(row)
    session.flush()
    forget_cached_hosts()
    return row


#: ``last_error`` a verified domain carries after one failed re-check.
RECHECK_PENDING_ERROR = "RecheckFailed"
#: DNS answers that say the record is really gone; anything else (timeouts,
#: unreachable name servers) says nothing about the record and changes nothing.
_DEFINITIVE_DNS_FAILURES = (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer)


def recheck_verified_domain(
    session: Session, row: TenantCustomDomain, *, resolver: Optional[object] = None
) -> str:
    """Re-run a verified domain's TXT challenge; ``"ok"``, ``"warned"``,
    ``"unverified"`` or ``"inconclusive"``. The caller commits.

    Verification is not forever: a domain whose record is gone (it lapsed, or
    changed hands) must stop naming the tenant. One definitive failure is
    recorded as a warning; a second consecutive one unverifies the domain,
    which also stops its emailed links. A transient DNS failure changes
    nothing, so a resolver outage never takes tenants' domains offline.
    """
    record_name = challenge_record_name(row.domain)
    now = datetime.now(timezone.utc)
    try:
        if resolver is not None:
            values = list(resolver(record_name))  # type: ignore[operator]
        else:
            values = _resolve_txt_records(record_name)
        present = row.verification_token in values
    except _DEFINITIVE_DNS_FAILURES:
        present = False
    except dns.exception.DNSException as exc:
        logger.warning("custom domain %s re-check inconclusive: %s", row.domain, type(exc).__name__)
        row.last_checked_at = now
        session.add(row)
        session.flush()
        return "inconclusive"
    row.last_checked_at = now
    if present:
        row.last_error = None
        outcome = "ok"
    elif row.last_error == RECHECK_PENDING_ERROR:
        row.verification_status = "failed"
        row.last_error = "TokenMissing"
        row.verified_at = None
        row.use_for_links = False
        outcome = "unverified"
    else:
        row.last_error = RECHECK_PENDING_ERROR
        outcome = "warned"
    session.add(row)
    session.flush()
    if outcome == "unverified":
        forget_cached_hosts()
    return outcome


class DomainNotVerifiedError(ValueError):
    """Raised when an action needs a verified domain. Endpoint maps to 409."""


class DomainNotServedError(ValueError):
    """The domain does not reach this deployment over HTTPS. Endpoint maps to 409."""


#: Path a verified domain answers on, proving it reaches this deployment.
PROOF_PATH = "/api/custom-domain-proof/"
_NONCE_SHAPE = re.compile(r"^[0-9a-f]{32}$")


def domain_proof(domain: str, nonce: str) -> str:
    """What this deployment answers for ``nonce`` on ``domain``; only it holds the key."""
    from backend.config import settings

    message = f"lodge-custom-domain-proof:{domain}:{nonce}".encode()
    return hmac.new(settings.secret_key.encode(), message, hashlib.sha256).hexdigest()


def valid_proof_nonce(nonce: str) -> bool:
    return bool(_NONCE_SHAPE.fullmatch(nonce))


async def prove_domain_serves_lodge(domain: str) -> None:
    """Fetch the domain's proof over HTTPS and check it, or raise :class:`DomainNotServedError`.

    Emailed links carry password-setup and sign-in secrets, so they may only
    point at a domain that answers as this deployment, with a valid
    certificate, right now. The fetch goes through the egress guard (public
    addresses only, every redirect re-checked). ``.localhost``/``.test``
    domains, admitted only for local runs, cannot be fetched that way and are
    taken as served.
    """
    from lodge_egress import EgressError, fetch_public_url

    if domain.rsplit(".", 1)[-1] in _LOCAL_TLDS and _local_tlds_allowed():
        return
    nonce = secrets.token_hex(16)
    try:
        body, _content_type = await fetch_public_url(
            f"https://{domain}{PROOF_PATH}{nonce}", timeout_seconds=10, max_bytes=4096
        )
        answer = json.loads(body).get("proof")
    except (EgressError, ValueError, AttributeError) as exc:
        raise DomainNotServedError(
            f"{domain} does not answer as this Lodge deployment over HTTPS yet"
        ) from exc
    if not isinstance(answer, str) or not hmac.compare_digest(answer, domain_proof(domain, nonce)):
        raise DomainNotServedError(f"{domain} answers, but not as this Lodge deployment")


def set_link_domain(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    domain_id: uuid.UUID,
    enabled: bool,
) -> TenantCustomDomain:
    """Make a verified domain the tenant's email-link domain, or stop using it.

    Enabling clears the flag on the tenant's other domains first, so the
    partial unique index never sees two. Raises ``LookupError`` for an
    unknown or cross-tenant id and :class:`DomainNotVerifiedError` when
    enabling an unverified domain.
    """
    row = session.get(TenantCustomDomain, domain_id)
    if row is None or row.tenant_id != tenant_id:
        raise LookupError("domain not found")
    if enabled and row.verification_status != "verified":
        raise DomainNotVerifiedError("verify the domain before using it for email links")
    if enabled:
        for other in list_domains(session, tenant_id=tenant_id):
            if other.id != row.id and other.use_for_links:
                other.use_for_links = False
                session.add(other)
        session.flush()
    row.use_for_links = enabled
    session.add(row)
    session.flush()
    return row


def link_origin(tenant_id: Optional[uuid.UUID]) -> Optional[str]:
    """The origin emailed links for ``tenant_id`` should use.

    The tenant's verified ``use_for_links`` domain over https, else
    ``LODGE_FRONTEND_URL``; ``None`` when neither exists.
    """
    from backend.core.db.session import get_session
    from backend.core.middleware.tenant_context import tenant_scope

    if tenant_id is not None:
        with tenant_scope(tenant_id), get_session() as session:
            domain = session.scalar(
                select(TenantCustomDomain.domain).where(
                    col(TenantCustomDomain.tenant_id) == tenant_id,
                    col(TenantCustomDomain.use_for_links).is_(True),
                    col(TenantCustomDomain.verification_status) == "verified",
                )
            )
        if domain:
            return f"https://{domain}"
    return configured_frontend_origin()


def remove_domain(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    domain_id: uuid.UUID,
) -> bool:
    """Delete a domain row. Returns True if a row was deleted,
    False if missing or owned by a different tenant (cross-
    tenant id-probe → silently false; caller maps to 404)."""
    row = session.get(TenantCustomDomain, domain_id)
    if row is None or row.tenant_id != tenant_id:
        return False
    session.delete(row)
    session.flush()
    forget_cached_hosts()
    return True


def host_to_domain(host: Optional[str]) -> Optional[str]:
    """The canonical domain a raw ``Host`` value names, or ``None``.

    Strips the optional port, lowercases, normalizes, and rejects IPs /
    empty / malformed shapes, so those never reach the DB.
    """
    if not host:
        return None
    candidate = host.strip()
    # Strip the optional ``:port`` suffix. IPv6 literals would
    # be ``[::1]:443``; the bracket form survives the rsplit
    # because the colon inside brackets is to the left of the
    # rightmost ``:``.
    if candidate.startswith("[") and "]" in candidate:
        # IPv6 literal — we'll reject it below regardless.
        candidate = candidate.split("]", 1)[0] + "]"
    elif ":" in candidate:
        candidate = candidate.rsplit(":", 1)[0]
    try:
        return validate_domain(candidate)
    except InvalidDomainError:
        return None


def resolve_domain_by_host(
    session: Session,
    *,
    host: Optional[str],
) -> Optional[TenantCustomDomain]:
    """The verified domain row a request hostname names, or ``None``.

    ``host`` is the raw ``Host`` (or trusted ``X-Forwarded-Host``) value.
    Soft-deleted tenants return None: CASCADE handles hard-delete via the
    FK, but a tombstoned tenant row lingers and must not serve anything.
    Callers inside a tenant request must run this with no ambient tenant
    (see ``request_host.resolve_request_host_tenant``); row security would
    otherwise hide other tenants' domains.
    """
    canonical = host_to_domain(host)
    if canonical is None:
        return None
    return session.scalar(
        select(TenantCustomDomain)
        .join(Tenant, col(Tenant.id) == col(TenantCustomDomain.tenant_id))
        .where(
            col(TenantCustomDomain.domain) == canonical,
            col(TenantCustomDomain.verification_status) == "verified",
            col(Tenant.deleted_at).is_(None),
        )
    )


def verified_hostnames(session: Session) -> list[str]:
    """Every verified domain of a live tenant, sorted.

    The TLS reconciler issues certificates for exactly this list.
    """
    rows = session.exec(
        select(TenantCustomDomain.domain)
        .join(Tenant, col(Tenant.id) == col(TenantCustomDomain.tenant_id))
        .where(
            col(TenantCustomDomain.verification_status) == "verified",
            col(Tenant.deleted_at).is_(None),
        )
        .order_by(col(TenantCustomDomain.domain))
    ).all()
    return list(rows)


__all__ = [
    "PROOF_PATH",
    "DomainCollisionError",
    "DomainNotServedError",
    "DomainNotVerifiedError",
    "InvalidDomainError",
    "add_domain",
    "challenge_record_name",
    "domain_proof",
    "host_to_domain",
    "check_domain_challenge",
    "link_origin",
    "list_domains",
    "prove_domain_serves_lodge",
    "recheck_verified_domain",
    "remove_domain",
    "resolve_domain_by_host",
    "routing_target",
    "set_link_domain",
    "valid_proof_nonce",
    "validate_domain",
    "verified_hostnames",
]
