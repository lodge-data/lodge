"""Daily re-check of every verified tenant custom domain's DNS TXT record.

A domain stays trusted (to name its tenant, serve its sign-in and receive
emailed links) only while its ``_lodge-verify`` record stays in place. See
``backend.enterprise.tenants.domains.recheck_verified_domain`` for how a
missing record is confirmed before the domain is unverified.
"""

from __future__ import annotations

import logging
from collections import Counter

from sqlmodel import Session, col, select

from backend.core.enterprise_hooks import recheck_verified_domain
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.tenants.custom_domains import TenantCustomDomain

logger = logging.getLogger(__name__)


def run_scheduled_custom_domain_recheck(session: Session) -> None:
    """Re-check each verified domain, committing per domain."""
    outcomes: Counter[str] = Counter()
    with tenant_scope(None):
        domain_ids = list(
            session.exec(
                select(TenantCustomDomain.id).where(
                    col(TenantCustomDomain.verification_status) == "verified"
                )
            )
        )
        for domain_id in domain_ids:
            row = session.get(TenantCustomDomain, domain_id)
            if row is None or row.verification_status != "verified":
                continue
            outcome = recheck_verified_domain(session, row)
            session.commit()
            outcomes[outcome] += 1
            if outcome == "unverified":
                logger.warning(
                    "custom domain %s of tenant %s unverified: its TXT record is gone",
                    row.domain,
                    row.tenant_id,
                )
    logger.info("custom domain re-check: %s", dict(outcomes))


__all__ = ["run_scheduled_custom_domain_recheck"]
