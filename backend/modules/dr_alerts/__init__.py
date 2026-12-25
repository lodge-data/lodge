"""DR alert rules.

Periodic checks that turn the disaster-recovery readiness signals
into alerts so operators page on a real DR regression instead of
finding it in the dashboard at 9 AM the next morning.

Four rules:

- ``dr.stale_backup`` — last successful walg_base_backups row
  is older than ``LODGE_DR_STALE_BACKUP_THRESHOLD_HOURS``.
- ``dr.archiver_failure`` — pg_stat_archiver shows a recent
  failed WAL push within
  ``LODGE_DR_ARCHIVER_FAILURE_WINDOW_HOURS``.
- ``dr.replication_disabled`` — the object-storage readiness
  probe reports any failed gate (replication rules disabled, etc.).
- ``dr.drill_failure`` — most recent restore drill (PITR or
  object-storage) finished as ``failure``.

Each rule has a stable fingerprint (``dr.X:scope``) so
``alerting.dispatch_alert`` dedups within its suppression window
— a stuck-failing condition pages once until it resolves, not
every 15 minutes for the duration of the outage.
"""

from backend.modules.dr_alerts.rules import (
    RULE_ARCHIVER_FAILURE,
    RULE_DRILL_FAILURE,
    RULE_REPLICATION,
    RULE_STALE_BACKUP,
    DrAlert,
    check_archiver_failure,
    check_drill_failure,
    check_replication,
    check_stale_backup,
)

__all__ = [
    "RULE_ARCHIVER_FAILURE",
    "RULE_DRILL_FAILURE",
    "RULE_REPLICATION",
    "RULE_STALE_BACKUP",
    "DrAlert",
    "check_archiver_failure",
    "check_drill_failure",
    "check_replication",
    "check_stale_backup",
]
