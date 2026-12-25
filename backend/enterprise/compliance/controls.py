"""SOC2 control rollup.

The ``/admin/compliance/evidence`` aggregator surfaces
*facts* about the deployment (audit chain row count, retention
policy count, encryption flags). This module sits one layer above
that - it maps each fact to the SOC2 Trust Services Criteria
control it satisfies and reports a four-state status.
"""

from __future__ import annotations

from sqlmodel import Session, select

from backend.enterprise.compliance.control_collectors import (
    _collect_audit_logging,
    _collect_authentication,
    _collect_encryption_at_rest_objects,
    _collect_encryption_at_rest_secrets,
    _collect_encryption_in_transit,
    _collect_observability,
    _collect_privileged_access,
    _collect_synthetic_monitoring,
)
from backend.enterprise.compliance.control_recovery_collectors import (
    _collect_base_backups,
    _collect_change_management,
    _collect_dr_alerts,
    _collect_object_storage_drill,
    _collect_pitr_drill,
    _collect_retention,
    _collect_tenant_export,
)
from backend.enterprise.compliance.controls_common import (
    STATUS_DEGRADED,
    STATUS_IMPLEMENTED,
    STATUS_MANUAL_ATTESTATION,
    STATUS_NOT_IMPLEMENTED,
    ControlReport,
    ControlsReport,
    _now,
)
from backend.models.audit.chain_verifications import AuditChainVerification


def collect_controls(session: Session) -> ControlsReport:
    """Assemble the full control rollup.

    Caller owns auth + session lifecycle; this function is read-only.
    Order matters: the dashboard renders controls in the order returned,
    grouped by category, so adjacent rows in the same category should appear
    together.
    """
    last_verify = (
        session.execute(
            select(AuditChainVerification)
            .order_by(AuditChainVerification.started_at.desc())  # type: ignore[attr-defined]
            .limit(1)
        )
        .scalars()
        .first()
    )
    controls = [
        _collect_authentication(),
        _collect_privileged_access(session, last_verify),
        _collect_audit_logging(last_verify),
        _collect_encryption_at_rest_objects(),
        _collect_encryption_at_rest_secrets(),
        _collect_encryption_in_transit(),
        _collect_synthetic_monitoring(session),
        _collect_observability(),
        _collect_base_backups(session),
        _collect_pitr_drill(session),
        _collect_object_storage_drill(session),
        _collect_tenant_export(session),
        _collect_dr_alerts(),
        _collect_retention(session),
        _collect_change_management(),
    ]
    return ControlsReport(collected_at=_now(), controls=controls)


__all__ = [
    "STATUS_DEGRADED",
    "STATUS_IMPLEMENTED",
    "STATUS_MANUAL_ATTESTATION",
    "STATUS_NOT_IMPLEMENTED",
    "ControlReport",
    "ControlsReport",
    "collect_controls",
]
