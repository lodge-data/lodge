"""DNS TXT-record domain verification for tenant OIDC allowlists.

A tenant's allowed_email_domains field on the OIDC config is a
comma-separated list of domains. Previously the field was advisory.
The sign-in gate read the global setting and ignored the per-tenant
list. This module adds verification: the sign-in gate honors a domain only
when (a) the operator has set require_verified_domain=true on the
config AND (b) a row in tenant_oidc_domain_verifications exists with
status='verified' for that domain.

Module ownership:

- parsing the comma-separated allowlist into the deduped lowercase
  domain set
- issuing a fresh challenge token for a (tenant, domain) pair (or
  re-using an existing pending row's token so the operator does not
  republish their TXT record on every "start" click)
- performing the actual TXT lookup (timeout-bounded)
- transitioning a pending row to ``verified`` or ``failed``

The challenge record name is fixed: ``_lodge-verify.<domain>``. The
record value is the literal challenge token. We accept any TXT
record at that FQDN whose value matches the token.
"""

from __future__ import annotations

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

from backend.models.tenants.oidc_domain_verifications import (
    TenantOidcDomainVerification,
)

logger = logging.getLogger(__name__)


CHALLENGE_RECORD_PREFIX = "_lodge-verify"
_DNS_LOOKUP_TIMEOUT_SECONDS = 5.0

# Per-RFC 1035: each label is 1-63 chars, alphanumeric or hyphen,
# starts and ends with alphanumeric. The full FQDN is at most 253
# characters and must contain at least one dot. Used to reject
# operator-supplied domains that don't look like real FQDNs before
# they hit the resolver — closes the "verify ownership of a parent
# domain by publishing on a subdomain you control" attack and
# bounds the input that lands in DB columns / log lines.
_DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)"
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$"
)

# Bound on a single TXT record value we persist or echo back. RFC
# 1035 caps each chunk at 255 bytes; multi-string concatenation is
# unbounded. We keep enough room for legitimate records (DKIM signs
# can run hundreds of bytes) but cap to avoid DB/log inflation from
# an over-eager registrar.
_MAX_TXT_VALUE_BYTES = 1024
_MAX_TXT_RECORDS = 16


class InvalidDomainError(ValueError):
    """Raised when a caller supplies a domain that fails the FQDN
    regex. Surfaced as 422 by the API so the operator sees a clear
    "fix the domain string" instead of a downstream resolver error.
    """


def _normalize_and_validate(domain: str) -> str:
    """Lowercase, strip, and validate the domain against the FQDN
    regex. Returns the normalized form. Raises
    :class:`InvalidDomainError` on failure.
    """
    normalized = domain.strip().lower()
    if not normalized:
        raise InvalidDomainError("domain must be non-empty")
    if not _DOMAIN_RE.match(normalized):
        raise InvalidDomainError(
            f"{domain!r} is not a valid fully-qualified domain name "
            "(must look like 'example.com', no scheme, no path)."
        )
    return normalized


def parse_allowed_domains(raw: Optional[str]) -> list[str]:
    """Parse the comma-separated allowed_email_domains field.

    Returns the deduped, lowercase, sorted list of domains. Empty
    entries (``"a, , b"`` -> ``["a", "b"]``) and whitespace are
    discarded. The sign-in gate calls this so its set comparison is
    case- and order-independent.
    """
    if not raw:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for token in raw.split(","):
        domain = token.strip().lower()
        if not domain or domain in seen:
            continue
        seen.add(domain)
        out.append(domain)
    out.sort()
    return out


def challenge_record_name(domain: str) -> str:
    """Return the FQDN the operator must publish a TXT record at.

    Validates the domain before composing the record name so an
    operator-supplied path-segment can never inject DNS query
    metadata.
    """
    return f"{CHALLENGE_RECORD_PREFIX}.{_normalize_and_validate(domain)}"


def _generate_token() -> str:
    """Fresh URL-safe random token. ~32 chars of entropy."""
    return f"lodge-verify-{secrets.token_urlsafe(24)}"


def list_verifications(
    session: Session,
    *,
    tenant_id: uuid.UUID,
) -> list[TenantOidcDomainVerification]:
    return list(
        session.exec(
            select(TenantOidcDomainVerification)
            .where(col(TenantOidcDomainVerification.tenant_id) == tenant_id)
            .order_by(col(TenantOidcDomainVerification.domain))
        )
    )


def get_verification(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    domain: str,
) -> Optional[TenantOidcDomainVerification]:
    domain_norm = _normalize_and_validate(domain)
    return session.exec(
        select(TenantOidcDomainVerification).where(
            col(TenantOidcDomainVerification.tenant_id) == tenant_id,
            col(TenantOidcDomainVerification.domain) == domain_norm,
        )
    ).first()


def start_challenge(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    domain: str,
    rotate_token: bool = False,
) -> TenantOidcDomainVerification:
    """Return the pending verification row for (tenant_id, domain),
    creating one if absent.

    A pending row's token is re-used by default. The operator who
    already published the TXT record should not have to republish
    it just because they clicked "verify" twice. Set
    ``rotate_token=True`` to force a fresh challenge.

    A row already in ``verified`` is left as-is unless rotate_token
    is set; the verify endpoint is the right path for re-checking.
    """
    domain_norm = _normalize_and_validate(domain)

    existing = get_verification(session, tenant_id=tenant_id, domain=domain_norm)
    if existing is not None:
        if existing.status == "verified" and not rotate_token:
            return existing
        if rotate_token or existing.status == "failed":
            existing.challenge_token = _generate_token()
            existing.status = "pending"
            existing.last_error = None
            existing.verified_at = None
            existing.last_checked_at = None
            existing.updated_at = datetime.now(timezone.utc)
            session.add(existing)
            session.commit()
            session.refresh(existing)
        return existing

    row = TenantOidcDomainVerification(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        domain=domain_norm,
        challenge_token=_generate_token(),
        status="pending",
    )
    session.add(row)
    try:
        session.commit()
    except IntegrityError:
        # Concurrent /challenge call beat us to the unique
        # (tenant_id, domain) constraint. Roll back our half-finished
        # insert and return the row the other request created.
        session.rollback()
        winner = get_verification(session, tenant_id=tenant_id, domain=domain_norm)
        if winner is None:
            # Should be impossible — the unique constraint fired so
            # a row must exist — but surface the original error if
            # the other writer's transaction somehow rolled back too.
            raise
        return winner
    session.refresh(row)
    return row


def _resolve_txt_records(record_name: str) -> list[str]:
    """Resolve TXT records at record_name.

    Returns the list of stringified values. Each TXT record can be
    multi-string per RFC 1035; we join the strings into a single
    value. Raises dns.exception.DNSException on any resolver failure
    (NXDOMAIN, NoAnswer, Timeout, etc.). Callers convert that into a
    structured last_error label for the audit.
    """
    resolver = dns.resolver.Resolver()
    resolver.lifetime = _DNS_LOOKUP_TIMEOUT_SECONDS
    resolver.timeout = _DNS_LOOKUP_TIMEOUT_SECONDS
    answers = resolver.resolve(record_name, "TXT")
    out: list[str] = []
    for rdata in answers:
        if len(out) >= _MAX_TXT_RECORDS:
            # An over-eager registrar can publish hundreds of TXT
            # records at the same name; we only need to find the
            # matching token, so cap at a reasonable upper bound.
            break
        # rdata.strings is a tuple[bytes, ...]; concatenate per RFC
        # 1035 and decode permissively in case a registrar emits UTF-8.
        # Truncate to bound DB/log writes from a malicious registrar.
        joined = b"".join(rdata.strings)[:_MAX_TXT_VALUE_BYTES]
        out.append(joined.decode("utf-8", errors="replace"))
    return out


def check_challenge(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    domain: str,
    resolver: Optional[object] = None,
) -> TenantOidcDomainVerification:
    """Run the TXT lookup for (tenant_id, domain) and update the row.

    On success: status=verified, verified_at stamped, last_error
    cleared.

    On failure: status=failed, last_error populated with a short
    caller-safe label (NoAnswer, NXDOMAIN, Timeout, TokenMismatch).
    The operator may rotate the token or re-check.

    The resolver kwarg is for tests. Pass a callable taking the
    record name and returning a list of strings to bypass DNS.
    """
    domain_norm = _normalize_and_validate(domain)
    row = get_verification(session, tenant_id=tenant_id, domain=domain_norm)
    if row is None:
        raise LookupError(
            f"No pending verification for tenant={tenant_id} domain={domain_norm!r}; "
            "call start_challenge first."
        )

    record_name = challenge_record_name(domain_norm)
    now = datetime.now(timezone.utc)
    try:
        if resolver is not None:
            values = list(resolver(record_name))  # type: ignore[operator]
        else:
            values = _resolve_txt_records(record_name)
    except dns.exception.DNSException as dns_exc:
        row.status = "failed"
        row.last_error = type(dns_exc).__name__
        row.last_checked_at = now
        row.updated_at = now
        session.add(row)
        session.commit()
        session.refresh(row)
        logger.info(
            "OIDC domain verification DNS error for tenant=%s domain=%s: %s",
            tenant_id,
            domain_norm,
            type(dns_exc).__name__,
        )
        return row

    expected = row.challenge_token
    if expected in values:
        row.status = "verified"
        row.last_error = None
        row.verified_at = now
        row.last_checked_at = now
        row.updated_at = now
    else:
        row.status = "failed"
        row.last_error = "TokenMismatch"
        row.last_checked_at = now
        row.updated_at = now
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def tenant_allowed_domains(
    tenant_config: Optional[object],
    verified_domains: Optional[set[str]],
) -> Optional[set[str]]:
    """The email domains a tenant's SSO config admits, or None when it sets no list.

    With ``require_verified_domain`` only the verified subset counts. None means
    the tenant imposes no per-tenant restriction, so the deployment-level
    allowlist (if any) applies. Shared by the sign-in gate and invitation
    creation so an invitation can never name an address the gate would refuse.
    """
    if tenant_config is None:
        return None
    configured = parse_allowed_domains(getattr(tenant_config, "allowed_email_domains", None))
    if not configured:
        return None
    if getattr(tenant_config, "require_verified_domain", False):
        verified = verified_domains or set()
        return {d for d in configured if d in verified}
    return set(configured)


def get_verified_domains(
    session: Session,
    *,
    tenant_id: uuid.UUID,
) -> set[str]:
    """Return the set of domains currently verified for tenant_id.

    The sign-in gate uses this to filter the OIDC config's
    allowed_email_domains down to verified entries when
    require_verified_domain is true.
    """
    rows = session.exec(
        select(TenantOidcDomainVerification.domain).where(
            col(TenantOidcDomainVerification.tenant_id) == tenant_id,
            col(TenantOidcDomainVerification.status) == "verified",
        )
    ).all()
    return {d for d in rows}


__all__ = [
    "CHALLENGE_RECORD_PREFIX",
    "InvalidDomainError",
    "challenge_record_name",
    "check_challenge",
    "get_verification",
    "get_verified_domains",
    "tenant_allowed_domains",
    "list_verifications",
    "parse_allowed_domains",
    "start_challenge",
]
