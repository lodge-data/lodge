"""Rule evaluators for the DR alert dispatcher.

Each rule is a pure read against existing tracking tables
(walg_base_backups, pitr_restore_drills,
object_storage_restore_drills) or runs the backup/object-storage
readiness probes. Returns ``None`` when the gate is healthy or a
:class:`DrAlert` describing the failure when not.

Rules deliberately don't dispatch alerts themselves — separation
keeps the rules unit-testable without mocking the HTTP poster
and lets the dispatcher handle channel routing + dedup
uniformly.

Fingerprints are stable for the same persistent failure so the
alerting service's suppression window collapses repeated ticks
into one page-out per incident, not one per tick. They DO
include enough scope (e.g. drill id for the most recent failed
drill) that a *new* failure of the same kind re-pages.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import text
from sqlmodel import Session, select

from backend.config import Settings
from backend.config import settings as _default_settings
from backend.models.communications.alert_channels import (
    SEVERITY_CRITICAL,
    SEVERITY_WARNING,
)
from backend.models.operations.object_storage_restore_drills import (
    STATUS_FAILURE as OBJECT_DRILL_FAILURE,
)
from backend.models.operations.object_storage_restore_drills import (
    ObjectStorageRestoreDrill,
)
from backend.models.operations.pitr_restore_drills import (
    STATUS_FAILURE as PITR_DRILL_FAILURE,
)
from backend.models.operations.pitr_restore_drills import (
    PitrRestoreDrill,
)
from backend.models.operations.walg_base_backups import (
    STATUS_SUCCESS as WALG_SUCCESS,
)
from backend.models.operations.walg_base_backups import (
    WalgBaseBackup,
)

logger = logging.getLogger(__name__)

# Rule identifiers — single source of truth for the strings that
# appear in DrAlert.rule, fingerprint prefixes, and audit/log
# lines. Module constants prevent silent drift between the rule
# function and its fingerprint shape.
RULE_STALE_BACKUP = "dr.stale_backup"
RULE_ARCHIVER_FAILURE = "dr.archiver_failure"
RULE_REPLICATION = "dr.replication_disabled"
RULE_DRILL_FAILURE = "dr.drill_failure"


def _ensure_utc(dt: datetime) -> datetime:
    """Coerce a naive datetime to UTC. Some Postgres drivers
    return naive timestamps even when the column is timestamptz;
    normalizing here keeps the per-rule comparisons safe."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class DrAlert:
    """One DR rule's verdict, ready for dispatch.

    ``fingerprint`` MUST be stable for the same persistent
    failure so the alerting service's window-based dedup does
    its job. Per-incident scope (drill id, last_failed_time
    epoch second) goes into the fingerprint when the operator
    should re-page on a *new* occurrence of the same shape.
    """

    rule: str
    severity: str
    title: str
    message: str
    fingerprint: str
    details: dict


def check_stale_backup(
    session: Session,
    *,
    settings: Optional[Settings] = None,
    now: Optional[datetime] = None,
) -> Optional[DrAlert]:
    """Fire when the last successful WAL-G base backup is older
    than ``LODGE_DR_STALE_BACKUP_THRESHOLD_HOURS``. A deployment
    that has never run a base backup also trips this — the
    operator needs to know the gate is broken.

    The fingerprint is rule-only (no per-occurrence scope)
    because a stale-backup state is one continuous incident:
    we want one page when it starts, not a fresh page when the
    threshold rolls forward another hour.
    """
    cfg = settings or _default_settings
    when = now or datetime.now(timezone.utc)
    threshold = timedelta(hours=cfg.dr_stale_backup_threshold_hours)

    last_success = session.scalars(
        select(WalgBaseBackup)
        .where(WalgBaseBackup.status == WALG_SUCCESS)
        .order_by(WalgBaseBackup.started_at.desc())  # type: ignore[attr-defined]
        .limit(1)
    ).first()

    if last_success is None:
        return DrAlert(
            rule=RULE_STALE_BACKUP,
            severity=SEVERITY_CRITICAL,
            title="No successful base backup recorded",
            message=(
                "WAL-G base backups are required for PITR restore. "
                "The walg_base_backups table has no successful runs."
            ),
            fingerprint=f"{RULE_STALE_BACKUP}:never",
            details={"threshold_hours": cfg.dr_stale_backup_threshold_hours},
        )

    started_at = _ensure_utc(last_success.started_at)
    age = when - started_at
    if age <= threshold:
        return None

    return DrAlert(
        rule=RULE_STALE_BACKUP,
        severity=SEVERITY_CRITICAL,
        title="Last base backup is stale",
        message=(
            f"Last successful WAL-G base backup was {age.total_seconds() / 3600:.1f}h ago "
            f"(threshold {cfg.dr_stale_backup_threshold_hours}h). PITR cannot recover beyond it."
        ),
        fingerprint=f"{RULE_STALE_BACKUP}:overdue",
        details={
            "last_started_at": started_at.isoformat(),
            "age_hours": round(age.total_seconds() / 3600, 1),
            "threshold_hours": cfg.dr_stale_backup_threshold_hours,
        },
    )


def check_archiver_failure(
    session: Session,
    *,
    settings: Optional[Settings] = None,
    now: Optional[datetime] = None,
) -> Optional[DrAlert]:
    """Fire when ``pg_stat_archiver`` shows a failed WAL push
    within the configured window. A view-missing failure is
    treated as healthy (some hardened Postgres images strip the
    view) — operators see that gap via the backup readiness probe
    instead.

    Fingerprint includes the failure timestamp so a brand-new
    archiver failure pages even if a recent one already
    suppressed.
    """
    cfg = settings or _default_settings
    when = now or datetime.now(timezone.utc)
    window = timedelta(hours=cfg.dr_archiver_failure_window_hours)

    try:
        row = session.execute(
            text("SELECT last_failed_time, last_archived_time, failed_count FROM pg_stat_archiver")
        ).first()
    except Exception:  # noqa: BLE001 — view missing on some images
        return None
    if row is None:
        return None

    last_failed = row[0]
    last_archived = row[1]
    failed_count = int(row[2] or 0)
    if last_failed is None:
        return None

    last_failed = _ensure_utc(last_failed)
    if last_archived is not None:
        last_archived = _ensure_utc(last_archived)

    # If the most recent successful archive happened AFTER the
    # most recent failure, the archiver has recovered. Skip.
    if last_archived is not None and last_archived > last_failed:
        return None

    if when - last_failed > window:
        return None

    return DrAlert(
        rule=RULE_ARCHIVER_FAILURE,
        severity=SEVERITY_CRITICAL,
        title="WAL archiver failure",
        message=(
            f"pg_stat_archiver reports a failed WAL push at "
            f"{last_failed.isoformat()}. WAL is not currently being "
            "shipped to the archive — PITR coverage is freezing."
        ),
        # Per-occurrence fingerprint: an admin who just acked
        # one archiver failure should get a fresh page if a new
        # failure happens later.
        fingerprint=f"{RULE_ARCHIVER_FAILURE}:{int(last_failed.timestamp())}",
        details={
            "last_failed_time": last_failed.isoformat(),
            "last_archived_time": (last_archived.isoformat() if last_archived else None),
            "failed_count": failed_count,
        },
    )


def check_replication(
    session: Session,
    *,
    settings: Optional[Settings] = None,
) -> Optional[DrAlert]:
    """Fire when the object-storage readiness probe reports a failed
    replication gate. The dangerous false-confidence shape
    (rules exist but every one is ``Disabled``) is the load-
    bearing failure — operators believe replication is
    protecting them when it isn't.

    Healthy / advisory / not_applicable states do NOT alert —
    advisory means "you might want this", and Lodge doesn't
    require replication on single-region deployments.
    """
    from backend.modules.object_storage.readiness import (
        STATUS_FAILED,
        evaluate_object_storage_readiness,
    )

    report = evaluate_object_storage_readiness(settings)
    failed = [g for g in report.gates if g.status == STATUS_FAILED]
    if not failed:
        return None

    failed_names = ", ".join(g.name for g in failed)
    return DrAlert(
        rule=RULE_REPLICATION,
        severity=SEVERITY_WARNING,
        title="Object-storage durability gate failed",
        message=(
            f"Object-storage readiness reports {len(failed)} failed gate(s): "
            f"{failed_names}. Common cause: replication rules "
            "configured but all set to Disabled."
        ),
        fingerprint=f"{RULE_REPLICATION}:{','.join(g.name for g in failed)}",
        details={
            "backend_type": report.backend_type,
            "bucket": report.bucket,
            "failed_gates": [
                {"name": g.name, "value": g.value, "message": g.message} for g in failed
            ],
        },
    )


def check_drill_failure(session: Session) -> Optional[DrAlert]:
    """Fire when the most recent drill (PITR or object-storage)
    finished as ``failure``. Looks at both drill types and
    surfaces whichever is most recent and failed — a successful
    drill suppresses (it's the canonical "we tested and it
    worked" evidence).
    """
    pitr_latest = session.scalars(
        select(PitrRestoreDrill)
        .order_by(PitrRestoreDrill.started_at.desc())  # type: ignore[attr-defined]
        .limit(1)
    ).first()
    obj_latest = session.scalars(
        select(ObjectStorageRestoreDrill)
        .order_by(ObjectStorageRestoreDrill.started_at.desc())  # type: ignore[attr-defined]
        .limit(1)
    ).first()

    candidates: list[tuple[str, datetime, str, Optional[str], str]] = []
    if pitr_latest is not None and pitr_latest.status == PITR_DRILL_FAILURE:
        candidates.append(
            (
                "pitr",
                pitr_latest.started_at,
                str(pitr_latest.id),
                pitr_latest.error_text,
                "PITR restore drill failed",
            )
        )
    if obj_latest is not None and obj_latest.status == OBJECT_DRILL_FAILURE:
        candidates.append(
            (
                "object_storage",
                obj_latest.started_at,
                str(obj_latest.id),
                obj_latest.error_text,
                "Object-storage restore drill failed",
            )
        )

    if not candidates:
        return None

    candidates.sort(key=lambda c: c[1], reverse=True)
    drill_type, started_at, drill_id, error_text, title = candidates[0]
    started_iso = _ensure_utc(started_at).isoformat()
    return DrAlert(
        rule=RULE_DRILL_FAILURE,
        severity=SEVERITY_WARNING,
        title=title,
        message=(
            f"The most recent {drill_type} drill (id={drill_id[:8]}, "
            f"started {started_iso}) failed. Investigate before relying "
            "on the archive for restore."
        ),
        # Per-drill fingerprint so a fresh failed drill re-pages,
        # while a failed-then-not-yet-rerun state stays
        # suppressed.
        fingerprint=f"{RULE_DRILL_FAILURE}:{drill_type}:{drill_id}",
        details={
            "drill_type": drill_type,
            "drill_id": drill_id,
            "started_at": started_iso,
            "error_text": error_text,
        },
    )


__all__ = [
    "DrAlert",
    "check_archiver_failure",
    "check_drill_failure",
    "check_replication",
    "check_stale_backup",
]
