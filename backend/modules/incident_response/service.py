"""Incident response export-bundle aggregator (M12).

Read-only. Builds a structured bundle describing what happened
during an incident — see ``__init__.py`` for the rationale. The
function is deliberately scoped to require an explicit time
window: an unbounded "give me everything" call is the kind of
operator-mistake that can dump months of audit history; making
the window mandatory removes the foot-gun.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select as sa_select
from sqlmodel import Session

from backend.config import settings
from backend.models.assets.versions import AssetVersion
from backend.models.audit.logs import AuditLog
from backend.models.publishing import PublishedDataset

logger = logging.getLogger(__name__)


# Hard caps so a wide window or a long lineage chain can't ship
# an unbounded JSON to the operator. Audit log row count is the
# usual driver; lineage walks are typically short.
_MAX_AUDIT_ROWS = 5000
_MAX_ASSET_VERSIONS = 500
_MAX_PUBLICATIONS = 500


@dataclass(frozen=True)
class AuditLogEntry:
    """Operator-visible whitelist of an audit_log row.

    ``details`` is the raw event-specific payload — operators need
    full visibility for forensic work, and the audit_log contract
    already prohibits secrets/passwords/raw tokens (see
    ``backend/models/audit_log.py``). The chain hash columns
    (``prev_hash``, ``row_hash``) are NOT included — the bundle
    is for operators reading the events, not re-verifying the
    chain (use the existing ``/admin/audit-chain/verifications``
    endpoint for that).
    """

    id: str
    created_at: str
    actor_user_id: Optional[str]
    actor_email: Optional[str]
    event_type: str
    outcome: str
    target_type: Optional[str]
    target_id: Optional[str]
    ip_address: Optional[str]
    details: dict[str, Any]


@dataclass(frozen=True)
class ConfigSnapshot:
    """Security-posture-relevant subset of ``settings``.

    The full settings object would include connection strings,
    embedding-model API keys (already secrets), and dozens of
    deploy knobs. The bundle includes only the flags an auditor
    needs to reconstruct posture: what was on/off, which
    scheduled tasks were enabled, which thresholds were set.
    Excludes anything that names or hints at a secret value.
    """

    collected_at: str
    audit_chain_verify_enabled: bool
    dlp_scan_enabled: bool
    dlp_block_on_findings: bool
    dr_alerts_enabled: bool
    synthetic_probes_enabled: bool
    tenant_exports_enabled: bool
    object_storage_encryption_set: bool  # bool only — never the key
    tenant_export_encryption_set: bool  # bool only
    metrics_enabled: bool
    sentry_configured: bool
    otel_enabled: bool
    oidc_enabled: bool


@dataclass(frozen=True)
class AssetLineageEntry:
    """One row in the lineage chain for the scoped asset.

    Polymorphic shape: ``kind`` is ``"version"`` (asset_versions
    row) or ``"publication"`` (PublishedDataset row). The two
    surfaces share the bundle's lineage section because incident
    investigators want both: "what shape was this asset over
    time" (versions) and "where did it get published from / to"
    (publication parent-child chain).
    """

    kind: str  # "version" | "publication"
    id: str
    created_at: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class IncidentBundle:
    """The full per-incident forensic snapshot."""

    started_at: str
    ended_at: str
    tenant_scope: Optional[str]
    asset_kind: Optional[str]
    asset_id: Optional[str]
    audit_entries: list[AuditLogEntry] = field(default_factory=list)
    audit_truncated: bool = False
    config: Optional[ConfigSnapshot] = None
    asset_lineage: list[AssetLineageEntry] = field(default_factory=list)
    asset_lineage_truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "tenant_scope": self.tenant_scope,
            "asset_kind": self.asset_kind,
            "asset_id": self.asset_id,
            "audit_entries": [asdict(e) for e in self.audit_entries],
            "audit_count": len(self.audit_entries),
            "audit_truncated": self.audit_truncated,
            "config": asdict(self.config) if self.config else None,
            "asset_lineage": [asdict(e) for e in self.asset_lineage],
            "asset_lineage_truncated": self.asset_lineage_truncated,
        }


def _scope_audit(stmt: Any, tenant_id: Optional[uuid.UUID]) -> Any:
    """STRICT tenant equality (no NULL-tenant
    fallback). The legacy NULL-tenant convention used elsewhere
    in the codebase ("legacy pre-tenant rows visible to all") is wrong
    here: NULL-tenant audit_log rows are system-level events
    (chain watermark advances, sysadmin actions, pre-backfill
    cross-tenant events) — including them in a tenant admin's
    bundle would leak other tenants' audit detail (emails,
    external_ids, group memberships) under the legacy-rows
    pretext. Sysadmin (tenant_id=None caller) gets the unfiltered
    view via the early-return above.
    """
    if tenant_id is None:
        return stmt
    return stmt.where(AuditLog.tenant_id == tenant_id)  # type: ignore[arg-type]


def _audit_slice(
    session: Session,
    started_at: datetime,
    ended_at: datetime,
    tenant_id: Optional[uuid.UUID],
) -> tuple[list[AuditLogEntry], bool]:
    stmt = (
        sa_select(AuditLog)
        .where(
            AuditLog.created_at >= started_at,  # type: ignore[arg-type, operator]
            AuditLog.created_at <= ended_at,  # type: ignore[arg-type, operator]
        )
        .order_by(AuditLog.created_at.asc())  # type: ignore[attr-defined]
        .limit(_MAX_AUDIT_ROWS + 1)  # +1 to detect truncation
    )
    stmt = _scope_audit(stmt, tenant_id)
    rows = list(session.execute(stmt).scalars().all())
    truncated = len(rows) > _MAX_AUDIT_ROWS
    if truncated:
        rows = rows[:_MAX_AUDIT_ROWS]
    entries = [
        AuditLogEntry(
            id=str(r.id),
            created_at=r.created_at.isoformat() if r.created_at else "",
            actor_user_id=str(r.actor_user_id) if r.actor_user_id else None,
            actor_email=r.actor_email,
            event_type=r.event_type,
            outcome=r.outcome,
            target_type=r.target_type,
            target_id=r.target_id,
            ip_address=r.ip_address,
            details=dict(r.details or {}),
        )
        for r in rows
    ]
    return entries, truncated


def _config_snapshot() -> ConfigSnapshot:
    """Read-only snapshot of security-posture-relevant settings.

    Bools and presence-flags only — never raw values. The OIDC
    client_secret, encryption keys, etc. are NEVER surfaced; only
    "is set" booleans land in the bundle.
    """
    return ConfigSnapshot(
        collected_at=datetime.now(timezone.utc).isoformat(),
        audit_chain_verify_enabled=settings.scheduled_audit_chain_verify_enabled,
        dlp_scan_enabled=settings.dlp_scan_enabled,
        dlp_block_on_findings=settings.dlp_block_on_findings,
        dr_alerts_enabled=settings.scheduled_dr_alerts_enabled,
        synthetic_probes_enabled=settings.scheduled_synthetic_probes_enabled,
        tenant_exports_enabled=settings.scheduled_tenant_exports_enabled,
        object_storage_encryption_set=bool((settings.object_storage_encryption_key or "").strip()),
        tenant_export_encryption_set=bool((settings.tenant_export_encryption_key or "").strip()),
        metrics_enabled=settings.metrics_enabled,
        sentry_configured=bool(settings.sentry_dsn),
        otel_enabled=settings.otel_enabled,
        oidc_enabled=settings.oidc_enabled,
    )


def _asset_lineage(
    session: Session,
    asset_kind: str,
    asset_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
) -> tuple[list[AssetLineageEntry], bool]:
    """Walk the version + publication chain for the scoped asset.

    Two SELECTs:
    1. asset_versions for (asset_kind, asset_id) — every snapshot.
    2. published_datasets where source_id = asset_id — every
       publication that originated from this asset, plus the
       parent-child chain via parent_publication_id (capped at
       MAX_PUBLICATIONS to bound a malicious or accidental
       cycle-shaped lineage).

    Tenant-scoped: a tenant admin sees only their tenant's
    lineage rows.
    """
    entries: list[AssetLineageEntry] = []

    # AssetVersion rows for the asset.
    version_stmt = (
        sa_select(AssetVersion)
        .where(
            AssetVersion.asset_kind == asset_kind,  # type: ignore[arg-type]
            AssetVersion.asset_id == asset_id,  # type: ignore[arg-type]
        )
        .order_by(AssetVersion.version_number.asc())  # type: ignore[attr-defined]
        .limit(_MAX_ASSET_VERSIONS + 1)
    )
    if tenant_id is not None:
        # /security M12: strict tenant equality — same rationale
        # as _scope_audit. AssetVersion rows for a foreign asset
        # would leak via the NULL-tenant fallback otherwise.
        version_stmt = version_stmt.where(
            AssetVersion.tenant_id == tenant_id  # type: ignore[arg-type]
        )
    versions = list(session.execute(version_stmt).scalars().all())
    truncated = len(versions) > _MAX_ASSET_VERSIONS
    if truncated:
        versions = versions[:_MAX_ASSET_VERSIONS]
    for v in versions:
        entries.append(
            AssetLineageEntry(
                kind="version",
                id=str(v.id),
                created_at=v.created_at.isoformat() if v.created_at else "",
                metadata={
                    "asset_kind": v.asset_kind,
                    "asset_id": str(v.asset_id),
                    "version_number": v.version_number,
                    "label": v.label,
                    "tenant_id": str(v.tenant_id) if v.tenant_id else None,
                },
            )
        )

    # PublishedDataset rows whose source_id = this asset.
    pub_stmt = (
        sa_select(PublishedDataset)
        .where(PublishedDataset.source_id == asset_id)  # type: ignore[arg-type]
        .order_by(PublishedDataset.created_at.asc())  # type: ignore[attr-defined]
        .limit(_MAX_PUBLICATIONS + 1)
    )
    if tenant_id is not None:
        pub_stmt = pub_stmt.where(
            PublishedDataset.tenant_id == tenant_id  # type: ignore[arg-type]
        )
    pubs = list(session.execute(pub_stmt).scalars().all())
    pub_trunc = len(pubs) > _MAX_PUBLICATIONS
    if pub_trunc:
        pubs = pubs[:_MAX_PUBLICATIONS]
        truncated = True
    for p in pubs:
        entries.append(
            AssetLineageEntry(
                kind="publication",
                id=str(p.id),
                created_at=p.created_at.isoformat() if p.created_at else "",
                metadata={
                    "label": p.label,
                    "source_type": p.source_type,
                    "source_id": str(p.source_id) if p.source_id else None,
                    "parent_publication_id": (
                        str(p.parent_publication_id) if p.parent_publication_id else None
                    ),
                    "visibility": p.visibility,
                    "tenant_id": str(p.tenant_id) if p.tenant_id else None,
                },
            )
        )

    return entries, truncated


def build_incident_bundle(
    session: Session,
    *,
    started_at: datetime,
    ended_at: datetime,
    tenant_id: Optional[uuid.UUID],
    asset_kind: Optional[str] = None,
    asset_id: Optional[uuid.UUID] = None,
) -> IncidentBundle:
    """Build a per-incident forensic bundle.

    ``started_at`` / ``ended_at`` are required — there's no
    "give me everything" mode. Operators who need full history
    should query the per-surface admin endpoints directly.

    ``tenant_id=None`` is sysadmin scope (cross-tenant);
    otherwise scoped to that tenant + legacy pre-tenant NULL-tenant
    rows. The function does NOT consult the request contextvar
    — the caller (admin endpoint) decides scope explicitly.

    ``asset_kind`` + ``asset_id`` are optional. When both are
    provided, the bundle includes the version + publication
    lineage for that asset. When omitted, the bundle covers
    audit + config only.

    Read-only. Caller owns audit emission of the bundle export
    itself (see admin endpoint).
    """
    if started_at > ended_at:
        raise ValueError("started_at must be <= ended_at")

    audit_entries, audit_truncated = _audit_slice(session, started_at, ended_at, tenant_id)
    config = _config_snapshot()

    lineage: list[AssetLineageEntry] = []
    lineage_truncated = False
    if asset_kind is not None and asset_id is not None:
        lineage, lineage_truncated = _asset_lineage(session, asset_kind, asset_id, tenant_id)

    return IncidentBundle(
        started_at=started_at.isoformat(),
        ended_at=ended_at.isoformat(),
        tenant_scope=str(tenant_id) if tenant_id else None,
        asset_kind=asset_kind,
        asset_id=str(asset_id) if asset_id else None,
        audit_entries=audit_entries,
        audit_truncated=audit_truncated,
        config=config,
        asset_lineage=lineage,
        asset_lineage_truncated=lineage_truncated,
    )


__all__ = [
    "AssetLineageEntry",
    "AuditLogEntry",
    "ConfigSnapshot",
    "IncidentBundle",
    "build_incident_bundle",
]
