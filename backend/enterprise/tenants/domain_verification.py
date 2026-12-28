"""DNS TXT challenge verification and HTTPS serving proofs for tenant custom domains."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import secrets
import uuid
from datetime import datetime, timezone
from typing import Optional

import dns.exception
import dns.resolver
from sqlmodel import Session

from backend.enterprise.tenants.request_host import forget_cached_hosts
from backend.models.tenants.custom_domains import TenantCustomDomain

logger = logging.getLogger(__name__)

_DNS_LOOKUP_TIMEOUT_SECONDS = 5.0
_MAX_TXT_RECORDS = 16
_MAX_TXT_VALUE_BYTES = 1024
_LOCAL_TLDS: frozenset[str] = frozenset({"localhost", "test"})

#: ``last_error`` a verified domain carries after one failed re-check.
RECHECK_PENDING_ERROR = "RecheckFailed"
#: DNS answers that say the record is really gone; anything else (timeouts,
#: unreachable name servers) says nothing about the record and changes nothing.
_DEFINITIVE_DNS_FAILURES = (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer)

#: Path a verified domain answers on, proving it reaches this deployment.
PROOF_PATH = "/api/custom-domain-proof/"
_NONCE_SHAPE = re.compile(r"^[0-9a-f]{32}$")


class DomainNotVerifiedError(ValueError):
    """Raised when an action needs a verified domain. Endpoint maps to 409."""


class DomainNotServedError(ValueError):
    """The domain does not reach this deployment over HTTPS. Endpoint maps to 409."""


def _local_tlds_allowed() -> bool:
    from backend.config import settings

    return bool(settings.custom_domains_allow_local_tlds)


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
    from backend.enterprise.tenants.domains import challenge_record_name

    row = session.get(TenantCustomDomain, domain_id)
    if row is None or row.tenant_id != tenant_id:
        raise LookupError("domain not found")

    record_name = challenge_record_name(row.domain)
    now = datetime.now(timezone.utc)
    try:
        if resolver is not None:
            values = list(resolver(record_name))  # type: ignore[operator]
        else:
            from backend.enterprise.tenants import domains as _domains

            values = _domains._resolve_txt_records(record_name)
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


def recheck_verified_domain(
    session: Session, row: TenantCustomDomain, *, resolver: Optional[object] = None
) -> str:
    """Re-run a verified domain's TXT challenge; ``"ok"``, ``"warned"``,
    ``"unverified"`` or ``"inconclusive"``. The caller commits."""
    from backend.enterprise.tenants.domains import challenge_record_name

    record_name = challenge_record_name(row.domain)
    now = datetime.now(timezone.utc)
    try:
        if resolver is not None:
            values = list(resolver(record_name))  # type: ignore[operator]
        else:
            from backend.enterprise.tenants import domains as _domains

            values = _domains._resolve_txt_records(record_name)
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


def domain_proof(domain: str, nonce: str) -> str:
    """What this deployment answers for ``nonce`` on ``domain``; only it holds the key."""
    from backend.config import settings

    message = f"lodge-custom-domain-proof:{domain}:{nonce}".encode()
    return hmac.new(settings.secret_key.encode(), message, hashlib.sha256).hexdigest()


def valid_proof_nonce(nonce: str) -> bool:
    return bool(_NONCE_SHAPE.fullmatch(nonce))


async def prove_domain_serves_lodge(domain: str) -> None:
    """Fetch the domain's proof over HTTPS and check it, or raise :class:`DomainNotServedError`."""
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


__all__ = [
    "DomainNotServedError",
    "DomainNotVerifiedError",
    "PROOF_PATH",
    "RECHECK_PENDING_ERROR",
    "_resolve_txt_records",
    "check_domain_challenge",
    "domain_proof",
    "prove_domain_serves_lodge",
    "recheck_verified_domain",
    "valid_proof_nonce",
]
