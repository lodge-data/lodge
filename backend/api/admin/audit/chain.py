"""Admin audit-chain verification report.

Two endpoints:

- ``GET /admin/audit-chain/verifications`` — newest-first list
  of past verification runs. Auditors and operators read this
  to confirm the chain has been continuously verified.
- ``POST /admin/audit-chain/verifications`` — trigger an on-
  demand verification (synchronous). Useful when an auditor
  asks "show me the chain is verified *right now*."

Both are admin-only. Verification raises into a critical alert
on tamper / truncation via the existing alerting service (see
``audit_chain_verify_task`` for the dispatch logic).
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel
from sqlmodel import select

import backend.core.ops.audit_chain as audit_chain
from backend.api.auth import require_system_admin
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.enterprise_hooks import require_enterprise_admin_entitlement, require_plan_feature
from backend.core.ops.tasks.compliance.audit_chain_verify import (
    _dispatch_alert as _dispatch_alert_for_verification,
)
from backend.models.audit.chain_verifications import (
    SOURCE_MANUAL,
    STATUS_TAMPERED,
    STATUS_TRUNCATED,
    STATUS_VERIFIED,
    AuditChainVerification,
    AuditChainVerificationRead,
)

logger = logging.getLogger(__name__)

# Enterprise-plan gate: every route in this router 403s on a
# Business deployment (see backend.enterprise.entitlements).
router = APIRouter(
    prefix="/admin/audit-chain",
    tags=["admin", "audit-chain"],
    dependencies=[
        Depends(require_enterprise_admin_entitlement),
        Depends(require_plan_feature("audit_log")),
    ],
)


class VerificationsResponse(BaseModel):
    verifications: list[AuditChainVerificationRead]


@router.get("/verifications", response_model=VerificationsResponse)
def list_verifications(
    _admin: AuthUser = Depends(require_system_admin),
    limit: int = Query(default=50, ge=1, le=500),
) -> VerificationsResponse:
    """Most-recent-first listing of past verification runs.

    Operators surface the most recent ``status='verified'`` row
    as audit evidence. ``status='tampered'`` rows surface the
    first divergence's row id + reason for incident response.
    """
    with get_session() as session:
        rows = session.scalars(
            select(AuditChainVerification)
            .order_by(AuditChainVerification.started_at.desc())  # type: ignore[attr-defined]
            .limit(limit)
        ).all()
        return VerificationsResponse(
            verifications=[AuditChainVerificationRead.model_validate(r) for r in rows],
        )


@router.post(
    "/verifications",
    response_model=AuditChainVerificationRead,
    status_code=status.HTTP_201_CREATED,
)
def trigger_verification(
    _admin: AuthUser = Depends(require_system_admin),
) -> AuditChainVerificationRead:
    """Run a synchronous verification now and persist the row.

    Synchronous because the audit log is bounded (Lodge's
    retention default is 30 days; even a busy deployment
    accumulates millions of rows, but the verifier streams
    them in batches and stays O(batch_size) in memory).
    Operators triggering this manually wait on the response so
    they see the verdict + duration directly without polling.
    """
    started = datetime.now(timezone.utc)
    actor_id: uuid.UUID | None
    try:
        actor_id = parse_actor(_admin)
    except Exception:  # noqa: BLE001
        actor_id = None
    with get_session() as session:
        result = audit_chain.verify_chain(session)
        finished = datetime.now(timezone.utc)
        duration_ms = max(0, int((finished - started).total_seconds() * 1000))

        status_map = {
            "verified": STATUS_VERIFIED,
            "tampered": STATUS_TAMPERED,
            "truncated": STATUS_TRUNCATED,
        }
        row_status = status_map.get(result.status, STATUS_TAMPERED)

        row = AuditChainVerification(
            started_at=started,
            finished_at=finished,
            status=row_status,
            total_rows=result.total_rows,
            verified_rows=result.verified_rows,
            first_tamper_id=result.first_tamper_id,
            first_tamper_reason=result.first_tamper_reason,
            duration_ms=duration_ms,
            actor_user_id=actor_id,
            source=SOURCE_MANUAL,
        )
        session.add(row)
        session.commit()
        session.refresh(row)

        if row_status != STATUS_VERIFIED:
            _dispatch_alert_for_verification(session, row)

        return AuditChainVerificationRead.model_validate(row)


__all__ = ["router"]
