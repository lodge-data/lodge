"""SOC 2 evidence and control reports for auditors.

Every read is recorded in the audit hash chain.
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from backend.api.auth import require_system_admin
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.enterprise_hooks import require_enterprise_admin_entitlement, require_plan_feature
from backend.core.ops.audit_log import record_event
from backend.enterprise.compliance import collect_controls, collect_evidence

router = APIRouter(
    prefix="/admin/compliance",
    tags=["admin", "compliance"],
    dependencies=[
        Depends(require_enterprise_admin_entitlement),
        Depends(require_plan_feature("compliance")),
    ],
)


class ComplianceEvidenceResponse(BaseModel):
    """SOC2-ready evidence envelope."""

    collected_at: str
    audit_chain: dict[str, Any]
    retention: dict[str, Any]
    object_storage: dict[str, Any]
    secrets: dict[str, Any]
    auth: dict[str, Any]
    observability: dict[str, Any]


class ControlEvidenceItem(BaseModel):
    """Per-control rollup item."""

    id: str
    criterion: str
    category: str
    title: str
    status: str
    summary: str
    evidence: dict[str, Any]
    last_evidence_at: Optional[str]


class ControlsResponse(BaseModel):
    """Envelope for ``GET /admin/compliance/controls``."""

    collected_at: str
    controls: list[ControlEvidenceItem]
    summary: dict[str, int]


@router.get("/evidence", response_model=ComplianceEvidenceResponse)
def compliance_evidence(
    user: AuthUser = Depends(require_system_admin),
) -> ComplianceEvidenceResponse:
    """Aggregate a current-state snapshot of implemented
    security + compliance controls.

    Admin-gated to avoid unauthenticated fingerprinting of the
    deployment before an attacker finds a real vulnerability.
    The data itself is not sensitive — aggregate counts + boolean
    feature-state flags — but the surface should match the rest
    of the ``/admin/*`` auth posture.

    Emits an ``admin.soc2.evidence`` audit event so an auditor
    can see every poll that collected evidence (and a future
    auditor can verify that regular collection happened).
    """
    actor = parse_actor(user)
    with get_session() as session:
        evidence = collect_evidence(session)
        record_event(
            session=session,
            event_type="admin.soc2.evidence",
            actor=user,
            details={
                "actor_id": str(actor),
                "audit_chain_verified": evidence.audit_chain.verified,
                "audit_chain_rows": evidence.audit_chain.total_rows,
            },
        )
    payload = evidence.to_dict()
    return ComplianceEvidenceResponse(**payload)


# ---------------------------------------------------------------------------
# SOC2 control rollup
# ---------------------------------------------------------------------------


@router.get("/controls", response_model=ControlsResponse)
def compliance_controls(
    user: AuthUser = Depends(require_system_admin),
) -> ControlsResponse:
    """SOC2 control rollup mapping each control to its current
    evidence source + status.

    Admin-gated to match the rest of ``/admin/*``. Aggregate counts +
    status flags only — no row-level content, no user identifiers.

    Emits an ``admin.soc2.controls`` audit event so polls are
    discoverable in the tamper-evident log alongside every other
    admin read of compliance evidence.
    """
    actor = parse_actor(user)
    with get_session() as session:
        report = collect_controls(session)
        payload = report.to_dict()
        record_event(
            session=session,
            event_type="admin.soc2.controls",
            actor=user,
            details={
                "actor_id": str(actor),
                **payload["summary"],
            },
        )
    return ControlsResponse(
        collected_at=payload["collected_at"],
        controls=[ControlEvidenceItem(**c) for c in payload["controls"]],
        summary=payload["summary"],
    )
