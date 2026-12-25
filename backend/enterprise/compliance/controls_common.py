"""Shared SOC2 control report types and status helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from backend.enterprise.compliance.evidence import iso_utc

# Each control's "fresh" / "stale" / "missing" boundaries. Centralised
# so a future tightening is one-line. Values match the documented
# RPO/RTO posture in docs/operations/operating.md (L11): daily base backup,
# monthly PITR drill, weekly object storage drill.
_AUDIT_CHAIN_VERIFY_FRESH = timedelta(hours=25)
_PROBE_FRESH = timedelta(hours=24)
_PROBE_OK_RATE_FRESH = 0.95
_PROBE_OK_RATE_DEGRADED = 0.80
_WALG_BACKUP_FRESH = timedelta(hours=25)
_WALG_BACKUP_DEGRADED = timedelta(days=7)
_PITR_DRILL_FRESH = timedelta(days=30)
_PITR_DRILL_DEGRADED = timedelta(days=90)
_OBJ_DRILL_FRESH = timedelta(days=7)
_OBJ_DRILL_DEGRADED = timedelta(days=30)
_TENANT_EXPORT_FRESH = timedelta(days=7)
_RETENTION_APPLIED_FRESH = timedelta(hours=25)


STATUS_IMPLEMENTED = "implemented"
STATUS_DEGRADED = "degraded"
STATUS_NOT_IMPLEMENTED = "not_implemented"
STATUS_MANUAL_ATTESTATION = "manual_attestation"


@dataclass(frozen=True)
class ControlReport:
    """One SOC2 control's current state.

    ``criterion`` is the SOC2 reference (e.g. ``CC6.1``). ``category``
    groups controls in the dashboard. ``evidence`` is a flat dict of
    scalars and short strings — auditor tooling polls this and parses
    by field name, so the keys are part of the contract.
    ``last_evidence_at`` is null for manual-attestation controls.
    """

    id: str
    criterion: str
    category: str
    title: str
    status: str  # one of STATUS_*
    summary: str
    evidence: dict[str, Any] = field(default_factory=dict)
    last_evidence_at: Optional[datetime] = None


@dataclass(frozen=True)
class ControlsReport:
    """The full rollup. ``collected_at`` is included so an auditor's
    toolchain can detect stale reports."""

    collected_at: datetime
    controls: list[ControlReport]

    def to_dict(self) -> dict[str, Any]:
        return {
            "collected_at": iso_utc(self.collected_at),
            "controls": [
                {
                    "id": c.id,
                    "criterion": c.criterion,
                    "category": c.category,
                    "title": c.title,
                    "status": c.status,
                    "summary": c.summary,
                    "evidence": c.evidence,
                    "last_evidence_at": iso_utc(c.last_evidence_at),
                }
                for c in self.controls
            ],
            "summary": self._counts(),
        }

    def _counts(self) -> dict[str, int]:
        out = {
            STATUS_IMPLEMENTED: 0,
            STATUS_DEGRADED: 0,
            STATUS_NOT_IMPLEMENTED: 0,
            STATUS_MANUAL_ATTESTATION: 0,
        }
        for c in self.controls:
            out[c.status] = out.get(c.status, 0) + 1
        return out


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: Optional[datetime]) -> Optional[datetime]:
    """SQLite tests can hand back naive datetimes; coerce to UTC for
    age comparisons. Postgres always returns tz-aware."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _format_age(delta: timedelta) -> str:
    """Render a duration as the largest unit that's at least 1."""
    seconds = int(delta.total_seconds())
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


__all__ = [
    "STATUS_DEGRADED",
    "STATUS_IMPLEMENTED",
    "STATUS_MANUAL_ATTESTATION",
    "STATUS_NOT_IMPLEMENTED",
    "ControlReport",
    "ControlsReport",
]
