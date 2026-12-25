"""Incident response export bundle (M12).

Single-call forensic snapshot capturing the audit trail, config
state, and affected asset lineage for a declared incident. The
bundle is the durable artifact an SOC 2 auditor or post-mortem
reviewer reaches for to reconstruct "what happened, who did it,
what data was affected, what was the deployment configuration at
the time."

Three components per bundle:

1. **Audit log slice** — every ``audit_log`` row in the
   ``[started_at, ended_at]`` window for the scoped tenant.
2. **Config snapshot** — the subset of ``settings`` that affect
   security posture (auth, encryption, alerting). Operator
   confirms what was on/off when the incident happened.
3. **Affected asset lineage** — when the caller specifies
   ``asset_kind`` + ``asset_id``, the bundle includes every
   ``AssetVersion`` row for that asset and walks the
   ``parent_publication_id`` chain on any related
   ``PublishedDataset`` rows. This is the "data lineage" piece
   auditors ask for: "show me every version of this dataset and
   every place it was published."

Distinct from the GDPR + tenant exports, which
ship per-subject/per-tenant data. The incident bundle is per-
incident — keyed by time window + optional scope, not by user.
"""

from backend.modules.incident_response.service import (
    AssetLineageEntry,
    AuditLogEntry,
    ConfigSnapshot,
    IncidentBundle,
    build_incident_bundle,
)

__all__ = [
    "AssetLineageEntry",
    "AuditLogEntry",
    "ConfigSnapshot",
    "IncidentBundle",
    "build_incident_bundle",
]
