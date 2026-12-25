"""Scheduled audit-chain verification (M03).

Runs ``audit_chain.verify_chain`` periodically and persists the
result in ``audit_chain_verifications``. The most recent
``verified=true`` row is the operator's evidence for SOC2 / HIPAA
auditors that the audit log hasn't been tampered since.

A ``status='tampered'`` or ``'truncated'`` result fans into the
existing alerting service with severity=critical so on-call
sees the breach the same tick it's detected. Fingerprint
includes the first-tamper row id so a *new* divergence pages
even if a previous one is still un-acked.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlmodel import Session

import backend.core.ops.audit_chain as audit_chain
from backend.models.audit.chain_verifications import (
    SOURCE_SCHEDULED,
    STATUS_TAMPERED,
    STATUS_TRUNCATED,
    STATUS_VERIFIED,
    AuditChainVerification,
)

logger = logging.getLogger(__name__)


def run_audit_chain_verification(session: Session) -> AuditChainVerification:
    """One verification tick: walk the chain, persist the result,
    dispatch an alert on divergence."""
    started = datetime.now(timezone.utc)
    result = audit_chain.verify_chain(session)
    finished = datetime.now(timezone.utc)
    duration_ms = max(0, int((finished - started).total_seconds() * 1000))

    # VerifyResult.status maps cleanly onto our enum.
    status_map = {
        "verified": STATUS_VERIFIED,
        "tampered": STATUS_TAMPERED,
        "truncated": STATUS_TRUNCATED,
    }
    status = status_map.get(result.status, STATUS_TAMPERED)

    row = AuditChainVerification(
        started_at=started,
        finished_at=finished,
        status=status,
        total_rows=result.total_rows,
        verified_rows=result.verified_rows,
        first_tamper_id=result.first_tamper_id,
        first_tamper_reason=result.first_tamper_reason,
        duration_ms=duration_ms,
        source=SOURCE_SCHEDULED,
    )
    session.add(row)
    session.commit()
    session.refresh(row)

    if status != STATUS_VERIFIED:
        _dispatch_alert(session, row)
    return row


def _dispatch_alert(session: Session, row: AuditChainVerification) -> None:
    try:
        from backend.models.communications.alert_channels import SEVERITY_CRITICAL
        from backend.modules.alerting import dispatch_alert
        from backend.modules.alerting.http_poster import default_poster
    except Exception:  # noqa: BLE001
        logger.exception("audit chain alert dispatch: import failed")
        return

    poster = default_poster()
    fingerprint_scope = (
        str(row.first_tamper_id)
        if row.first_tamper_id is not None
        else f"truncated:{row.verified_rows}"
    )
    try:
        dispatch_alert(
            session,
            severity=SEVERITY_CRITICAL,
            title=f"Audit chain {row.status}",
            message=(
                f"Audit chain verification finished as {row.status}. "
                f"Verified {row.verified_rows} of {row.total_rows} rows. "
                f"First divergence: {row.first_tamper_reason or 'tail truncated'}."
            ),
            fingerprint=f"audit_chain_verify:{fingerprint_scope}",
            poster=poster,
            details={
                "verification_id": str(row.id),
                "status": row.status,
                "total_rows": row.total_rows,
                "verified_rows": row.verified_rows,
                "first_tamper_id": (
                    str(row.first_tamper_id) if row.first_tamper_id is not None else None
                ),
            },
        )
    except Exception:  # noqa: BLE001
        logger.exception("audit chain alert dispatch failed")


__all__ = ["run_audit_chain_verification"]
