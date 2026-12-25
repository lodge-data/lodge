"""Compliance admin endpoints.

Surfaces:
- GDPR Article 20 (portability) — `GET /users/{id}/export`
- GDPR Article 17 (erasure) — `POST /users/{id}/erase`

All are audited (recorded in the audit hash chain), so every
compliance action leaves a tamper-evident trail.
"""

from __future__ import annotations

import logging
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from backend.api.admin_compliance.schemas import (
    EraseResponse,
    EraseSectionReport,
    TenantExportResponse,
    UserExportResponse,
)
from backend.api.auth import require_system_admin
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import assert_row_tenant_visible, get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.enterprise_hooks import require_enterprise_admin_entitlement, require_plan_feature
from backend.core.ops.audit_log import record_event
from backend.models.access.users import User
from backend.modules.compliance import (
    DlpBlockedError,
    EraseError,
    apply_dlp_check,
    erase_user_data,
)
from backend.modules.compliance.admin_export import build_admin_export
from backend.modules.compliance.dlp import (
    SURFACE_TENANT_EXPORT,
    SURFACE_USER_EXPORT,
)

logger = logging.getLogger(__name__)

# Enterprise-plan gate: every route in this router 403s on a
# Business deployment (see backend.enterprise.entitlements).
router = APIRouter(
    prefix="/admin/compliance",
    tags=["admin", "compliance"],
    dependencies=[
        Depends(require_enterprise_admin_entitlement),
        Depends(require_plan_feature("compliance")),
    ],
)


@router.get(
    "/users/{user_id}/export",
    response_model=UserExportResponse,
)
def export_user_data(
    user_id: uuid.UUID,
    max_rows_per_table: int = Query(
        default=50_000,
        ge=1,
        le=100_000,
        description=(
            "Per-table row cap. Defaults to 50 000; the 100 000 "
            "ceiling bounds worst-case bundle size at roughly "
            "3.6M rows across 36 sections — well under request-"
            "memory limits. Users who exceed this (extremely "
            "heavy telemetry) need a paginated streaming export, "
            "tracked as a follow-on. Capped sections set "
            "``truncated=true`` and the response ``truncated_any`` "
            "flag signals the operator to act."
        ),
    ),
    admin: AuthUser = Depends(require_tenant_capability("tenant.governance.manage")),
) -> UserExportResponse:
    """GDPR Article 20: return a machine-readable bundle of
    every row the target user appears in. Admin-only (a regular
    user could perhaps self-export via a different route; that
    surface is out of scope here). 404 on missing user.

    Emits an ``admin.gdpr.export`` audit event so the portability
    response itself is discoverable by a future auditor.
    """
    actor = parse_actor(admin)
    with get_session() as session:
        target = session.get(User, user_id)
        if target is None:
            raise HTTPException(status_code=404, detail="user not found")
        assert_row_tenant_visible(target.tenant_id, detail="user not found")
        bundle = build_admin_export(
            session,
            actor=admin,
            mode="user",
            target=user_id,
            max_rows_per_table=max_rows_per_table,
        )
        # DLP scan before returning the bundle. Emits a
        # `dlp.scan` audit row with finding counts (never matched
        # text). Block mode (settings.dlp_block_on_findings)
        # raises DlpBlockedError → 409 below.
        try:
            apply_dlp_check(
                bundle.sections,
                surface=SURFACE_USER_EXPORT,
                target_id=str(user_id),
                session=session,
                actor=admin,
            )
        except DlpBlockedError as exc:
            session.commit()  # Persist the dlp.scan audit row
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"DLP block: {exc.result.total_count} sensitive "
                    f"pattern(s) detected across {len(exc.result.findings)} "
                    "category(ies). De-identify before exporting."
                ),
            ) from exc
        # Audit after build succeeds — never emit a "did export"
        # event when the export itself failed (e.g. a malformed
        # row serialization).
        record_event(
            session=session,
            event_type="admin.gdpr.export",
            required=True,
            actor=admin,
            target_type="user",
            target_id=str(user_id),
            details={
                "actor_id": str(actor),
                "sections": len(bundle.sections),
                "truncated_any": bundle.truncated_any,
            },
        )
    return UserExportResponse(
        user_id=bundle.user_id,
        exported_at=bundle.exported_at,
        manifest_version=bundle.manifest_version,
        sections=bundle.sections,
        truncated_any=bundle.truncated_any,
    )


@router.post(
    "/users/{user_id}/erase",
    response_model=EraseResponse,
)
def erase_user(
    user_id: uuid.UUID,
    heir_user_id: Optional[uuid.UUID] = Query(
        default=None,
        description=(
            "Receives ownership of rows where the column is "
            "NOT NULL and the record must survive (projects, "
            "published datasets). MUST be an active admin. "
            "Required when the target user has any reassignable "
            "rows; optional when they don't."
        ),
    ),
    dry_run: bool = Query(
        default=True,
        description=(
            "Preview without mutating. Defaults to True so a "
            "mis-issued request can't destroy data. Set false "
            "to execute."
        ),
    ),
    admin: AuthUser = Depends(
        require_tenant_capability("tenant.governance.manage", read_tenant_records=True)
    ),
) -> EraseResponse:
    """Delete + anonymize + reassign per-spec for the target
    user, then drop the User row.

    On success, emits an ``admin.gdpr.erasure`` audit event
    that itself lands in the audit hash chain — a permanent,
    tamper-evident record that the erasure was executed.
    """
    if heir_user_id == user_id:
        raise HTTPException(
            status_code=400,
            detail="heir_user_id must differ from the erasure target",
        )
    actor = parse_actor(admin)
    # An admin cannot erase themselves via this endpoint: the
    # audit row that records the erasure would FK to a User
    # row being deleted in the same transaction. Admins in
    # that situation should ask a different admin to execute.
    if actor == user_id:
        raise HTTPException(
            status_code=400,
            detail=(
                "cannot erase yourself — ask a different admin "
                "to execute so the audit row survives the "
                "transaction"
            ),
        )
    with get_session() as session:
        target = session.get(User, user_id)
        if target is None:
            raise HTTPException(status_code=404, detail="user not found")
        assert_row_tenant_visible(target.tenant_id, detail="user not found")
        try:
            report = erase_user_data(
                session,
                user_id=user_id,
                heir_user_id=heir_user_id,
                dry_run=dry_run,
            )
        except EraseError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        if not dry_run:
            # Inline the audit write so the erasure + audit row
            # commit atomically in one transaction. ``record_event``
            # commits itself and swallows failures — using it here
            # would let erasure succeed while audit silently
            # rolls back, breaking the compliance-grade trail.
            from backend.core.ops.audit_chain import (
                acquire_chain_lock,
                advance_chain_watermark,
                compute_row_hash,
                get_latest_hash,
                normalize_row_timestamps_for_hash,
            )
            from backend.models.audit.logs import AuditLog

            audit_entry = AuditLog(
                actor_user_id=actor,
                actor_email=admin.email,
                event_type="admin.gdpr.erasure",
                outcome="success",
                target_type="user",
                target_id=str(user_id),
                details={
                    "actor_id": str(actor),
                    "heir_user_id": (str(heir_user_id) if heir_user_id else None),
                    "rows_affected": report.total_rows_affected,
                    "retained_sections": report.retained_sections,
                },
            )
            acquire_chain_lock(session)
            prev_hash = get_latest_hash(session)
            normalize_row_timestamps_for_hash(audit_entry)
            audit_entry.prev_hash = prev_hash
            audit_entry.row_hash = compute_row_hash(prev_hash, audit_entry)
            session.add(audit_entry)
            # Match the watermark contract enforced in record_event so
            # the GDPR erasure path advances the same anchor used by
            # the SOC2 verifier.
            advance_chain_watermark(session, audit_entry.row_hash)
            session.commit()
    return EraseResponse(
        user_id=report.user_id,
        heir_user_id=report.heir_user_id,
        dry_run=report.dry_run,
        sections=[
            EraseSectionReport(
                label=s.label,
                strategy=s.strategy,
                rows_affected=s.rows_affected,
            )
            for s in report.sections
        ],
        retained_sections=report.retained_sections,
        user_row_deleted=report.user_row_deleted,
        total_rows_affected=report.total_rows_affected,
    )


# ---------------------------------------------------------------------------
# Tenant-level export
# ---------------------------------------------------------------------------


@router.get(
    "/tenants/{tenant_id}/export",
    response_model=TenantExportResponse,
)
def export_tenant_data(
    tenant_id: uuid.UUID,
    max_rows_per_table: int = Query(
        default=50_000,
        ge=1,
        le=100_000,
        description=(
            "Per-table row cap. Defaults to 50 000; capped sections "
            "surface truncated=true in the response."
        ),
    ),
    admin: AuthUser = Depends(require_system_admin),
) -> TenantExportResponse:
    """Export all data scoped to a tenant as a machine-readable JSON bundle.

    Useful for:
    - Disaster recovery (export before migration to a new deployment)
    - Data portability for institutional clients who need to move to
      a different platform
    - Auditing what data exists under a tenant before deletion

    ``tenant_id`` must match a real Tenant row.  Returns 404 if not found.

    Emits an ``admin.tenant.export`` audit event so the export itself
    is recorded in the tamper-evident audit chain.

    Secrets are excluded: ``TenantSecret.ciphertext``, ``ApiKey.key_hash``,
    ``WebhookSubscription.secret``, and ``AlertChannel.auth_token_encrypted``
    are never present in the bundle.  Non-sensitive metadata from those
    tables (names, timestamps, rate limits, etc.) is included.
    """
    from backend.models.tenants.tenants import Tenant as TenantModel

    actor = parse_actor(admin)
    with get_session() as session:
        tenant_row = session.get(TenantModel, tenant_id)
        if tenant_row is None:
            raise HTTPException(status_code=404, detail="tenant not found")

        bundle = build_admin_export(
            session,
            actor=admin,
            mode="tenant",
            target=tenant_id,
            max_rows_per_table=max_rows_per_table,
        )

        # DLP scan before returning the bundle.
        try:
            apply_dlp_check(
                bundle.sections,
                surface=SURFACE_TENANT_EXPORT,
                target_id=str(tenant_id),
                session=session,
                actor=admin,
            )
        except DlpBlockedError as exc:
            session.commit()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"DLP block: {exc.result.total_count} sensitive "
                    f"pattern(s) detected across {len(exc.result.findings)} "
                    "category(ies). De-identify before exporting."
                ),
            ) from exc

        record_event(
            session=session,
            event_type="admin.tenant.export",
            required=True,
            actor=admin,
            target_type="tenant",
            target_id=str(tenant_id),
            details={
                "actor_id": str(actor),
                "sections": len(bundle.sections),
                "truncated_any": bundle.truncated_any,
            },
        )

    return TenantExportResponse(
        tenant_id=bundle.tenant_id,
        exported_at=bundle.exported_at,
        manifest_version=bundle.manifest_version,
        sections=bundle.sections,
        truncated_any=bundle.truncated_any,
    )
