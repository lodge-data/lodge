"""Backup, recovery, retention, and change-management SOC2 control collectors."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func
from sqlmodel import Session, select

from backend.config import settings
from backend.enterprise.compliance.controls_common import (
    _OBJ_DRILL_DEGRADED,
    _OBJ_DRILL_FRESH,
    _PITR_DRILL_DEGRADED,
    _PITR_DRILL_FRESH,
    _RETENTION_APPLIED_FRESH,
    _TENANT_EXPORT_FRESH,
    _WALG_BACKUP_DEGRADED,
    _WALG_BACKUP_FRESH,
    STATUS_DEGRADED,
    STATUS_IMPLEMENTED,
    STATUS_MANUAL_ATTESTATION,
    STATUS_NOT_IMPLEMENTED,
    ControlReport,
    _aware,
    _format_age,
    _now,
)
from backend.models.operations.object_storage_restore_drills import (
    STATUS_SUCCESS as OBJ_DRILL_SUCCESS,
)
from backend.models.operations.object_storage_restore_drills import (
    ObjectStorageRestoreDrill,
)
from backend.models.operations.pitr_restore_drills import (
    STATUS_SUCCESS as PITR_DRILL_SUCCESS,
)
from backend.models.operations.pitr_restore_drills import (
    PitrRestoreDrill,
)
from backend.models.operations.retention_policies import RetentionPolicy
from backend.models.operations.walg_base_backups import (
    STATUS_SUCCESS as WALG_SUCCESS,
)
from backend.models.operations.walg_base_backups import (
    WalgBaseBackup,
)
from backend.models.tenants.exports import (
    STATUS_SUCCESS as TENANT_EXPORT_SUCCESS,
)
from backend.models.tenants.exports import (
    TenantExport,
)


def _collect_base_backups(session: Session) -> ControlReport:
    """A1.2 — Backup. Implemented when a successful WAL-G base
    backup completed within the freshness window."""
    last = (
        session.execute(
            select(WalgBaseBackup)
            .where(WalgBaseBackup.status == WALG_SUCCESS)
            .order_by(WalgBaseBackup.started_at.desc())  # type: ignore[attr-defined]
            .limit(1)
        )
        .scalars()
        .first()
    )
    if last is None:
        return ControlReport(
            id="a1_2_base_backups",
            criterion="A1.2",
            category="backup_recovery",
            title="WAL-G base backups",
            status=STATUS_NOT_IMPLEMENTED,
            summary="No successful base backups recorded.",
            evidence={},
        )
    started_at = _aware(last.started_at)
    age = _now() - started_at if started_at else timedelta(days=999)
    if age <= _WALG_BACKUP_FRESH:
        status = STATUS_IMPLEMENTED
        summary = f"Last successful base backup {_format_age(age)} ago."
    elif age <= _WALG_BACKUP_DEGRADED:
        status = STATUS_DEGRADED
        summary = f"Last successful base backup is {_format_age(age)} old (daily cadence expected)."
    else:
        status = STATUS_DEGRADED
        summary = f"Last successful base backup is {_format_age(age)} old — RPO is breached."
    return ControlReport(
        id="a1_2_base_backups",
        criterion="A1.2",
        category="backup_recovery",
        title="WAL-G base backups",
        status=status,
        summary=summary,
        evidence={
            "last_backup_id": str(last.id),
            "last_backup_size_bytes": last.size_bytes,
            "last_backup_source": last.source,
        },
        last_evidence_at=started_at,
    )


def _collect_pitr_drill(session: Session) -> ControlReport:
    """A1.3 — Recovery testing (PITR drill)."""
    last = (
        session.execute(
            select(PitrRestoreDrill)
            .where(PitrRestoreDrill.status == PITR_DRILL_SUCCESS)
            .order_by(PitrRestoreDrill.started_at.desc())  # type: ignore[attr-defined]
            .limit(1)
        )
        .scalars()
        .first()
    )
    if last is None:
        return ControlReport(
            id="a1_3_pitr_drill",
            criterion="A1.3",
            category="backup_recovery",
            title="PITR restore drill",
            status=STATUS_NOT_IMPLEMENTED,
            summary="No successful PITR drills recorded.",
            evidence={},
        )
    started_at = _aware(last.started_at)
    age = _now() - started_at if started_at else timedelta(days=999)
    if age <= _PITR_DRILL_FRESH:
        status = STATUS_IMPLEMENTED
        summary = f"Last successful drill {_format_age(age)} ago."
    elif age <= _PITR_DRILL_DEGRADED:
        status = STATUS_DEGRADED
        summary = f"Last successful drill {_format_age(age)} ago — monthly cadence expected."
    else:
        status = STATUS_DEGRADED
        summary = (
            f"Last successful drill {_format_age(age)} ago — recovery testing severely overdue."
        )
    return ControlReport(
        id="a1_3_pitr_drill",
        criterion="A1.3",
        category="backup_recovery",
        title="PITR restore drill",
        status=status,
        summary=summary,
        evidence={
            "last_drill_id": str(last.id),
            "last_drill_user_count": last.user_count,
            "last_drill_project_count": last.project_count,
        },
        last_evidence_at=started_at,
    )


def _collect_object_storage_drill(session: Session) -> ControlReport:
    """A1.3 — Object-storage restore testing."""
    last = (
        session.execute(
            select(ObjectStorageRestoreDrill)
            .where(ObjectStorageRestoreDrill.status == OBJ_DRILL_SUCCESS)
            .order_by(ObjectStorageRestoreDrill.started_at.desc())  # type: ignore[attr-defined]
            .limit(1)
        )
        .scalars()
        .first()
    )
    if last is None:
        return ControlReport(
            id="a1_3_object_storage_drill",
            criterion="A1.3",
            category="backup_recovery",
            title="Object-storage restore drill",
            status=STATUS_NOT_IMPLEMENTED,
            summary="No successful object-storage drills recorded.",
            evidence={},
        )
    started_at = _aware(last.started_at)
    age = _now() - started_at if started_at else timedelta(days=999)
    if age <= _OBJ_DRILL_FRESH:
        status = STATUS_IMPLEMENTED
        summary = f"Last successful drill {_format_age(age)} ago."
    elif age <= _OBJ_DRILL_DEGRADED:
        status = STATUS_DEGRADED
        summary = f"Last successful drill {_format_age(age)} ago — weekly cadence expected."
    else:
        status = STATUS_DEGRADED
        summary = (
            f"Last successful drill {_format_age(age)} ago — blob-layer "
            "recovery testing severely overdue."
        )
    return ControlReport(
        id="a1_3_object_storage_drill",
        criterion="A1.3",
        category="backup_recovery",
        title="Object-storage restore drill",
        status=status,
        summary=summary,
        evidence={
            "last_drill_id": str(last.id),
            "sample_size": last.sample_size,
            "success_count": last.success_count,
            "failure_count": last.failure_count,
        },
        last_evidence_at=started_at,
    )


def _collect_tenant_export(session: Session) -> ControlReport:
    """C1.1 — Confidentiality and portability via encrypted tenant exports."""
    key = (settings.tenant_export_encryption_key or "").strip()
    if not key:
        return ControlReport(
            id="c1_1_tenant_export",
            criterion="C1.1",
            category="data_lifecycle",
            title="Tenant data export",
            status=STATUS_NOT_IMPLEMENTED,
            summary="Tenant-export encryption key is unset.",
            evidence={"encryption_key_set": False},
        )
    if not settings.scheduled_tenant_exports_enabled:
        return ControlReport(
            id="c1_1_tenant_export",
            criterion="C1.1",
            category="data_lifecycle",
            title="Tenant data export",
            status=STATUS_DEGRADED,
            summary=("Encryption key set but the scheduled exporter is disabled."),
            evidence={
                "encryption_key_set": True,
                "scheduled_task_enabled": False,
            },
        )
    last = (
        session.execute(
            select(TenantExport)
            .where(TenantExport.status == TENANT_EXPORT_SUCCESS)
            .order_by(TenantExport.started_at.desc())  # type: ignore[attr-defined]
            .limit(1)
        )
        .scalars()
        .first()
    )
    if last is None:
        return ControlReport(
            id="c1_1_tenant_export",
            criterion="C1.1",
            category="data_lifecycle",
            title="Tenant data export",
            status=STATUS_DEGRADED,
            summary="Exporter is wired but no successful exports yet.",
            evidence={
                "encryption_key_set": True,
                "scheduled_task_enabled": True,
                "last_export": None,
            },
        )
    started_at = _aware(last.started_at)
    age = _now() - started_at if started_at else timedelta(days=999)
    status = STATUS_IMPLEMENTED if age <= _TENANT_EXPORT_FRESH else STATUS_DEGRADED
    return ControlReport(
        id="c1_1_tenant_export",
        criterion="C1.1",
        category="data_lifecycle",
        title="Tenant data export",
        status=status,
        summary=f"Last successful export {_format_age(age)} ago.",
        evidence={
            "encryption_key_set": True,
            "scheduled_task_enabled": True,
            "last_export_id": str(last.id),
            "last_export_size_bytes": last.size_bytes,
            "last_export_key_fingerprint": last.encryption_key_fingerprint,
        },
        last_evidence_at=started_at,
    )


def _collect_dr_alerts() -> ControlReport:
    """CC7.3 — Incident detection. Implemented when the scheduled
    DR-alert evaluator is enabled. Per-rule firing is event-driven
    so absence of alerts is the expected state, not evidence of
    misconfiguration."""
    enabled = settings.scheduled_dr_alerts_enabled
    return ControlReport(
        id="cc7_3_dr_alerts",
        criterion="CC7.3",
        category="incident_response",
        title="DR alert rules",
        status=STATUS_IMPLEMENTED if enabled else STATUS_NOT_IMPLEMENTED,
        summary=(
            "Stale-backup, archiver, replication, and drill-failure rules evaluate on schedule."
            if enabled
            else "DR alert evaluator is disabled."
        ),
        evidence={"scheduled_task_enabled": enabled},
    )


def _collect_retention(session: Session) -> ControlReport:
    """C1.2 — Data minimisation via retention policies."""
    policies = list(session.scalars(select(RetentionPolicy)).all())
    enabled = [p for p in policies if p.enabled]
    if not enabled:
        return ControlReport(
            id="c1_2_retention",
            criterion="C1.2",
            category="data_lifecycle",
            title="Retention policies",
            status=STATUS_NOT_IMPLEMENTED,
            summary="No retention policies are enabled.",
            evidence={
                "policy_count": len(policies),
                "enabled_count": 0,
            },
        )
    if not settings.scheduled_retention_policies_enabled:
        return ControlReport(
            id="c1_2_retention",
            criterion="C1.2",
            category="data_lifecycle",
            title="Retention policies",
            status=STATUS_DEGRADED,
            summary=("Policies are enabled but the scheduled retention task is disabled."),
            evidence={
                "policy_count": len(policies),
                "enabled_count": len(enabled),
                "scheduled_task_enabled": False,
            },
        )
    last_applied_stmt = select(func.max(RetentionPolicy.last_applied_at)).where(
        RetentionPolicy.enabled.is_(True)  # type: ignore[attr-defined]
    )
    last_applied = _aware(session.execute(last_applied_stmt).scalar())
    if last_applied is None:
        return ControlReport(
            id="c1_2_retention",
            criterion="C1.2",
            category="data_lifecycle",
            title="Retention policies",
            status=STATUS_DEGRADED,
            summary="Policies are enabled but have never been applied.",
            evidence={
                "policy_count": len(policies),
                "enabled_count": len(enabled),
                "scheduled_task_enabled": True,
                "last_applied_at": None,
            },
        )
    age = _now() - last_applied
    status = STATUS_IMPLEMENTED if age <= _RETENTION_APPLIED_FRESH else STATUS_DEGRADED
    return ControlReport(
        id="c1_2_retention",
        criterion="C1.2",
        category="data_lifecycle",
        title="Retention policies",
        status=status,
        summary=f"Retention last applied {_format_age(age)} ago.",
        evidence={
            "policy_count": len(policies),
            "enabled_count": len(enabled),
            "scheduled_task_enabled": True,
        },
        last_evidence_at=last_applied,
    )


def _collect_change_management() -> ControlReport:
    """CC8.1 — Change management for code/infrastructure deploys.
    Lodge ships as a self-hosted container; deploy cadence and
    review process live in the operator's CI/CD, which the app
    can't introspect. Manual attestation."""
    return ControlReport(
        id="cc8_1_change_management",
        criterion="CC8.1",
        category="change_management",
        title="Code-deploy change management",
        status=STATUS_MANUAL_ATTESTATION,
        summary=(
            "Operator confirms code changes go through review + CI "
            "before deploy. Application cannot observe the upstream "
            "git/CI workflow."
        ),
        evidence={},
    )


__all__ = [
    "_collect_base_backups",
    "_collect_pitr_drill",
    "_collect_object_storage_drill",
    "_collect_tenant_export",
    "_collect_dr_alerts",
    "_collect_retention",
    "_collect_change_management",
]
