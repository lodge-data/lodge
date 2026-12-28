"""Access, audit, encryption, and monitoring SOC2 control collectors."""

from __future__ import annotations

from typing import Optional

from sqlalchemy import func
from sqlmodel import Session, select

from backend.config import settings
from backend.enterprise.compliance.controls_common import (
    _AUDIT_CHAIN_VERIFY_FRESH,
    _PROBE_FRESH,
    _PROBE_OK_RATE_DEGRADED,
    _PROBE_OK_RATE_FRESH,
    STATUS_DEGRADED,
    STATUS_IMPLEMENTED,
    STATUS_MANUAL_ATTESTATION,
    STATUS_NOT_IMPLEMENTED,
    ControlReport,
    _aware,
    _now,
)
from backend.models.audit.chain_verifications import (
    STATUS_VERIFIED,
    AuditChainVerification,
)
from backend.models.audit.logs import AuditLog
from backend.models.operations.synthetic_probe_results import (
    STATUS_OK as PROBE_OK,
)
from backend.models.operations.synthetic_probe_results import (
    SyntheticProbeResult,
)


def _collect_authentication() -> ControlReport:
    """CC6.1 — Logical access. Implemented when at least one
    strong-auth path is available: OIDC, SAML, or password login
    with server-side API key hashing."""
    if settings.oidc_enabled or settings.saml_enabled:
        enabled_methods = [
            method
            for method, enabled in (
                ("OIDC", settings.oidc_enabled),
                ("SAML", settings.saml_enabled),
            )
            if enabled
        ]
        return ControlReport(
            id="cc6_1_authentication",
            criterion="CC6.1",
            category="access_control",
            title="Authentication",
            status=STATUS_IMPLEMENTED,
            summary=f"Enterprise SSO is enabled through {', '.join(enabled_methods)}.",
            evidence={
                "oidc_enabled": settings.oidc_enabled,
                "saml_enabled": settings.saml_enabled,
                "scim_enabled": bool((settings.scim_auth_token or "").strip()),
                "oidc_require_mfa": settings.oidc_require_mfa,
                "admin_require_mfa": settings.admin_require_mfa,
            },
        )
    return ControlReport(
        id="cc6_1_authentication",
        criterion="CC6.1",
        category="access_control",
        title="Authentication",
        status=STATUS_DEGRADED,
        summary=(
            "Enterprise SSO is not enabled. Password + API-key auth remains "
            "available but enterprise tenants typically require SSO."
        ),
        evidence={
            "oidc_enabled": False,
            "saml_enabled": False,
            "scim_enabled": bool((settings.scim_auth_token or "").strip()),
            "oidc_require_mfa": settings.oidc_require_mfa,
            "admin_require_mfa": settings.admin_require_mfa,
        },
    )


def _collect_privileged_access(
    session: Session,
    last_verify: Optional[AuditChainVerification],
) -> ControlReport:
    """CC6.2 — Privileged access. Implemented when admin actions
    are recorded in the tamper-evident audit log AND the chain
    verifies. Without verified hash chain, the audit trail isn't
    trustworthy.

    Takes ``last_verify`` as a parameter rather than re-querying so
    this control and ``cc7_2_audit_chain_integrity`` see the same
    row — otherwise a verification inserted between the two queries
    would produce an internally inconsistent rollup.
    """
    admin_event_count_stmt = select(func.count()).select_from(AuditLog)
    admin_event_count = int(session.execute(admin_event_count_stmt).scalar() or 0)

    if last_verify is None:
        return ControlReport(
            id="cc6_2_privileged_access",
            criterion="CC6.2",
            category="access_control",
            title="Privileged-access logging",
            status=STATUS_DEGRADED if admin_event_count else STATUS_NOT_IMPLEMENTED,
            summary=(
                "Audit log is recording admin actions but the chain verifier has never run."
                if admin_event_count
                else "No admin audit events recorded yet."
            ),
            evidence={
                "admin_event_count": admin_event_count,
                "last_verification": None,
            },
        )

    started_at = _aware(last_verify.started_at)
    fresh = (
        last_verify.status == STATUS_VERIFIED
        and started_at is not None
        and _now() - started_at <= _AUDIT_CHAIN_VERIFY_FRESH
    )
    status = STATUS_IMPLEMENTED if fresh and admin_event_count else STATUS_DEGRADED
    return ControlReport(
        id="cc6_2_privileged_access",
        criterion="CC6.2",
        category="access_control",
        title="Privileged-access logging",
        status=status,
        summary=(f"Audit chain {last_verify.status}; {admin_event_count} admin events recorded."),
        evidence={
            "admin_event_count": admin_event_count,
            "last_verification_id": str(last_verify.id),
            "last_verification_status": last_verify.status,
            "last_verification_total_rows": last_verify.total_rows,
        },
        last_evidence_at=started_at,
    )


def _collect_audit_logging(
    last_verify: Optional[AuditChainVerification],
) -> ControlReport:
    """CC7.2 — Continuous monitoring of audit log integrity.
    Implemented when the scheduled verifier is enabled AND the most
    recent run completed with status=verified within the freshness
    window."""
    enabled = settings.scheduled_audit_chain_verify_enabled
    if not enabled:
        return ControlReport(
            id="cc7_2_audit_chain_integrity",
            criterion="CC7.2",
            category="audit_logging",
            title="Audit-chain integrity verification",
            status=STATUS_NOT_IMPLEMENTED,
            summary="Scheduled audit-chain verification is disabled.",
            evidence={"scheduled_task_enabled": False},
        )
    if last_verify is None:
        return ControlReport(
            id="cc7_2_audit_chain_integrity",
            criterion="CC7.2",
            category="audit_logging",
            title="Audit-chain integrity verification",
            status=STATUS_DEGRADED,
            summary="Verifier is enabled but has not run yet.",
            evidence={
                "scheduled_task_enabled": True,
                "last_verification": None,
            },
        )

    started_at = _aware(last_verify.started_at)
    if last_verify.status != STATUS_VERIFIED:
        # Tampered or truncated — surface as degraded with the
        # tamper id so an operator sees the failure mode without
        # having to drill into the audit-chain verification report.
        return ControlReport(
            id="cc7_2_audit_chain_integrity",
            criterion="CC7.2",
            category="audit_logging",
            title="Audit-chain integrity verification",
            status=STATUS_DEGRADED,
            summary=(f"Most recent verification reported {last_verify.status}."),
            evidence={
                "scheduled_task_enabled": True,
                "last_verification_id": str(last_verify.id),
                "last_verification_status": last_verify.status,
                "first_tamper_id": (
                    str(last_verify.first_tamper_id) if last_verify.first_tamper_id else None
                ),
                "first_tamper_reason": last_verify.first_tamper_reason,
            },
            last_evidence_at=started_at,
        )

    fresh = started_at is not None and _now() - started_at <= _AUDIT_CHAIN_VERIFY_FRESH
    return ControlReport(
        id="cc7_2_audit_chain_integrity",
        criterion="CC7.2",
        category="audit_logging",
        title="Audit-chain integrity verification",
        status=STATUS_IMPLEMENTED if fresh else STATUS_DEGRADED,
        summary=(
            f"Verified {last_verify.total_rows} rows."
            if fresh
            else ("Last verification succeeded but is older than the freshness window.")
        ),
        evidence={
            "scheduled_task_enabled": True,
            "last_verification_id": str(last_verify.id),
            "last_verification_status": last_verify.status,
            "last_verification_total_rows": last_verify.total_rows,
        },
        last_evidence_at=started_at,
    )


def _collect_encryption_at_rest_objects() -> ControlReport:
    """CC6.7 — Encryption at rest, object storage layer."""
    key = (settings.object_storage_encryption_key or "").strip()
    return ControlReport(
        id="cc6_7_encryption_object_storage",
        criterion="CC6.7",
        category="encryption",
        title="Object-storage encryption",
        status=STATUS_IMPLEMENTED if key else STATUS_NOT_IMPLEMENTED,
        summary=(
            "Object-storage encryption key is configured."
            if key
            else "Object-storage encryption key is unset."
        ),
        evidence={"object_storage_encrypted": bool(key)},
    )


def _collect_encryption_at_rest_secrets() -> ControlReport:
    """CC6.7 — Encryption at rest, secrets layer. Webhook secrets
    are Fernet-wrapped and API keys are SHA-256 hashed regardless
    of deployment config."""
    return ControlReport(
        id="cc6_7_encryption_secrets",
        criterion="CC6.7",
        category="encryption",
        title="Secrets-at-rest encryption",
        status=STATUS_IMPLEMENTED,
        summary="Webhook secrets Fernet-wrapped; API keys SHA-256 hashed.",
        evidence={
            "webhook_secrets_encrypted": True,
            "api_key_hashing": True,
        },
    )


def _collect_encryption_in_transit() -> ControlReport:
    """CC6.7 — Encryption in transit. TLS termination is the
    operator's nginx config; the application can't observe it
    programmatically, so this requires manual attestation."""
    return ControlReport(
        id="cc6_7_encryption_in_transit",
        criterion="CC6.7",
        category="encryption",
        title="TLS in transit",
        status=STATUS_MANUAL_ATTESTATION,
        summary=(
            "TLS termination is the operator's nginx/ingress "
            "responsibility. Confirm the deployment serves only "
            "HTTPS and HSTS is enabled."
        ),
        evidence={},
    )


def _collect_synthetic_monitoring(session: Session) -> ControlReport:
    """CC7.1 — Detection of issues. Implemented when the scheduled
    probe runner is enabled AND at least one probe ran inside the
    freshness window AND the rolling pass-rate clears the threshold.
    """
    if not settings.scheduled_synthetic_probes_enabled:
        return ControlReport(
            id="cc7_1_synthetic_monitoring",
            criterion="CC7.1",
            category="monitoring",
            title="Synthetic probes",
            status=STATUS_NOT_IMPLEMENTED,
            summary="Synthetic probe runner is disabled.",
            evidence={"scheduled_task_enabled": False},
        )

    cutoff = _now() - _PROBE_FRESH
    rows = list(
        session.execute(
            select(SyntheticProbeResult)
            .where(SyntheticProbeResult.started_at >= cutoff)
            .order_by(SyntheticProbeResult.started_at.desc())  # type: ignore[attr-defined]
        )
        .scalars()
        .all()
    )
    if not rows:
        return ControlReport(
            id="cc7_1_synthetic_monitoring",
            criterion="CC7.1",
            category="monitoring",
            title="Synthetic probes",
            status=STATUS_DEGRADED,
            summary=("Probe runner is enabled but has produced no results in the last 24h."),
            evidence={"scheduled_task_enabled": True, "results_24h": 0},
        )

    ok = sum(1 for r in rows if r.status == PROBE_OK)
    total = len(rows)
    rate = ok / total
    last_started = _aware(rows[0].started_at)
    if rate >= _PROBE_OK_RATE_FRESH:
        status = STATUS_IMPLEMENTED
        summary = f"Pass rate {ok}/{total} ({rate:.0%}) over the last 24h."
    elif rate >= _PROBE_OK_RATE_DEGRADED:
        status = STATUS_DEGRADED
        summary = (
            f"Pass rate {ok}/{total} ({rate:.0%}) — below the "
            f"{int(_PROBE_OK_RATE_FRESH * 100)}% threshold."
        )
    else:
        status = STATUS_DEGRADED
        summary = (
            f"Pass rate {ok}/{total} ({rate:.0%}) is critically low; "
            "investigate failing probes immediately."
        )
    return ControlReport(
        id="cc7_1_synthetic_monitoring",
        criterion="CC7.1",
        category="monitoring",
        title="Synthetic probes",
        status=status,
        summary=summary,
        evidence={
            "scheduled_task_enabled": True,
            "results_24h": total,
            "ok_24h": ok,
            "ok_rate_24h": round(rate, 4),
        },
        last_evidence_at=last_started,
    )


def _collect_observability() -> ControlReport:
    """CC4.1 — Continuous monitoring (telemetry pipeline)."""
    metrics = settings.metrics_enabled
    sentry = bool(settings.sentry_dsn)
    otel = settings.otel_enabled
    if metrics and (sentry or otel):
        status = STATUS_IMPLEMENTED
        summary = "Metrics + error-tracking pipeline configured."
    elif metrics:
        status = STATUS_DEGRADED
        summary = "Metrics enabled but no error-tracking sink configured."
    else:
        status = STATUS_NOT_IMPLEMENTED
        summary = "Metrics + error-tracking are disabled."
    return ControlReport(
        id="cc4_1_observability",
        criterion="CC4.1",
        category="monitoring",
        title="Observability pipeline",
        status=status,
        summary=summary,
        evidence={
            "metrics_enabled": metrics,
            "sentry_configured": sentry,
            "otel_enabled": otel,
        },
    )


__all__ = [
    "_collect_authentication",
    "_collect_privileged_access",
    "_collect_audit_logging",
    "_collect_encryption_at_rest_objects",
    "_collect_encryption_at_rest_secrets",
    "_collect_encryption_in_transit",
    "_collect_synthetic_monitoring",
    "_collect_observability",
]
