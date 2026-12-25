"""Evidence-backed operator settlement of uncertain resource consumption."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, select

from backend.core.llm.config import AgentConfig
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ops.audit_log import record_event
from backend.models.usage.admissions import UsageAdmission
from backend.modules.metering.admission import lock_scope, settle
from backend.modules.metering.ai_funding import AI_COST, FundedCall, settle_ai_call


def reconcile(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    admission_id: uuid.UUID,
    operator: str,
    evidence: str,
    actual: int | None = None,
    usage: dict[str, Any] | None = None,
) -> UsageAdmission:
    """Commit settlement and its required audit event in the same transaction.

    This operator-only service never contacts providers or refunds an operation
    merely because it is old. Evidence must establish that execution has stopped
    and identify the observed usage (including verified zero-cost failures).
    """
    if not operator.strip() or not evidence.strip():
        raise ValueError("Operator identity and reconciliation evidence are required")
    row = session.exec(
        select(UsageAdmission).where(
            UsageAdmission.id == admission_id, UsageAdmission.tenant_id == tenant_id
        )
    ).one()
    if row.metric == AI_COST:
        if usage is None or actual is not None or tenant_id is None:
            raise ValueError("AI reconciliation requires provider token usage")
        call = FundedCall(
            row.id,
            tenant_id,
            row.payer,
            AgentConfig(
                api_key="",
                base_url=None,
                provider=row.details["provider"],
                model=row.details["model"],
            ),
        )
        settle_ai_call(session, call, usage)
    else:
        if actual is None or usage is not None:
            raise ValueError("Resource reconciliation requires the actual quantity")
        settle(session, tenant_id=tenant_id, admission_id=admission_id, actual=actual)
    if row.actual is None:
        raise ValueError("Evidence lacks complete usage or known pricing; reservation remains")
    with tenant_scope(tenant_id):
        record_event(
            session=session,
            event_type="admin.usage.reconcile",
            actor_email=operator,
            target_type="usage_admission",
            target_id=str(admission_id),
            required=True,
            details={
                "evidence": evidence,
                "metric": row.metric,
                "actual": row.actual,
                "payer": row.payer,
            },
        )
    return row


def release_stopped_worker_slot(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    admission_id: uuid.UUID,
    operator: str,
    evidence: str,
) -> UsageAdmission:
    """Release a worker slot after an operator attests it has stopped.

    The operator must verify that the specific execution has ended; this
    function records their evidence but does not independently verify it.
    Age or a missing heartbeat alone is not proof. The unsettled usage remains
    in the allowance and invoice under the existing reconciliation policy.
    """
    if not operator.strip() or not evidence.strip():
        raise ValueError("Operator identity and evidence of termination are required")
    return _release_worker_slot(
        session,
        tenant_id=tenant_id,
        admission_id=admission_id,
        evidence=evidence,
        event_type="admin.usage.worker_slot_released",
        actor_email=operator,
        expected_owner=None,
    )


def release_verified_worker_slot(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    admission_id: uuid.UUID,
    evidence: str,
    expected_owner: dict[str, str],
) -> UsageAdmission:
    """Release a slot after a trusted provider has proved its execution ended."""
    if not evidence.strip():
        raise ValueError("Provider evidence of termination is required")
    return _release_worker_slot(
        session,
        tenant_id=tenant_id,
        admission_id=admission_id,
        evidence=evidence,
        event_type="system.usage.worker_slot_released",
        actor_email=None,
        expected_owner=expected_owner,
    )


def _release_worker_slot(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    admission_id: uuid.UUID,
    evidence: str,
    event_type: str,
    actor_email: str | None,
    expected_owner: dict[str, str] | None,
) -> UsageAdmission:
    lock_scope(session, tenant_id, "resources")
    row = session.exec(
        select(UsageAdmission)
        .where(UsageAdmission.id == admission_id, UsageAdmission.tenant_id == tenant_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    if (
        row.metric != "compute_ms"
        or row.payer != "lodge"
        or row.actual is not None
        or row.details.get("kind") != "job"
        or not row.details.get("actor")
        or not row.details.get("message_id")
    ):
        raise ValueError("Admission is not an unsettled worker execution slot")
    if row.details.get("concurrency_released") is True:
        raise ValueError("Worker execution slot is already released")
    if expected_owner is not None and row.details.get("execution_owner") != expected_owner:
        raise ValueError("Worker execution owner changed during verification")
    try:
        row.status = "uncertain"
        row.details = {**row.details, "concurrency_released": True}
        session.add(row)
        with tenant_scope(tenant_id):
            record_event(
                session=session,
                event_type=event_type,
                actor_email=actor_email,
                target_type="usage_admission",
                target_id=str(admission_id),
                required=True,
                details={
                    "evidence": evidence,
                    "actor": row.details["actor"],
                    "message_id": row.details["message_id"],
                },
            )
    except Exception:
        session.rollback()
        raise
    return row
