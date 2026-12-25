"""Scheduled backup-integrity verification task.

Probes the N most recent backup files with ``pg_restore --list`` to
confirm they are not corrupt or truncated.  The check is lightweight —
no Postgres connection required, no data restored.

Results are recorded as ``backup.verify`` audit events.  A failed
verification also fires an alert via the alert-channel dispatcher so
operators are paged before they discover corruption at restore time.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

import backend.core.ops.backup as backup_ops
from backend.config import settings
from backend.core.ops.audit_log import record_event
from backend.core.ops.scheduled_tasks.cancellation import (
    raise_if_task_cancelled,
    report_task_progress,
)

logger = logging.getLogger(__name__)
_TASK_NAME = "backup_verify_daily"
_CANCELLED = "Backup verification cancelled by an operator."


def run_backup_verification(session: Session) -> None:
    """Probe recent backup files and record audit events for each result.

    Individual file failures are isolated — one corrupt file never
    prevents the rest from being checked.  All results are recorded;
    a summary INFO log is emitted at the end.
    """
    count = settings.backup_verify_count
    raise_if_task_cancelled(session, _TASK_NAME, _CANCELLED)
    report_task_progress(
        session,
        _TASK_NAME,
        phase="starting",
        message=f"Preparing to verify the {count} most recent backup file(s).",
    )
    raise_if_task_cancelled(session, _TASK_NAME, _CANCELLED)

    def _progress(
        phase: str,
        message: str,
        current: int | None,
        total: int | None,
    ) -> None:
        raise_if_task_cancelled(session, _TASK_NAME, _CANCELLED)
        report_task_progress(
            session,
            _TASK_NAME,
            phase=phase,
            message=message,
            current=current,
            total=total,
        )
        raise_if_task_cancelled(session, _TASK_NAME, _CANCELLED)

    results = backup_ops.verify_recent_backups(count, progress_callback=_progress)

    if not results:
        report_task_progress(
            session,
            _TASK_NAME,
            phase="complete",
            message="No backup files found to verify.",
            current=0,
            total=0,
        )
        logger.info("Backup integrity check: no backup files found")
        return

    valid_count = sum(1 for r in results if r.valid)
    failed_count = len(results) - valid_count

    for r in results:
        outcome = "success" if r.valid else "failure"
        details: dict = {
            "valid": r.valid,
            "object_count": r.object_count,
        }
        if r.error:
            details["error"] = r.error

        record_event(
            session=session,
            event_type="backup.verify",
            outcome=outcome,
            actor=None,
            actor_email="scheduler",
            target_type="backup",
            target_id=r.filename,
            details=details,
        )

    logger.info(
        "Backup integrity check complete: %d valid, %d failed (checked %d)",
        valid_count,
        failed_count,
        len(results),
    )
    report_task_progress(
        session,
        _TASK_NAME,
        phase="complete" if failed_count == 0 else "failed",
        message=(
            f"Backup verification complete: {valid_count} valid, "
            f"{failed_count} failed."
        ),
        current=len(results),
        total=len(results),
    )

    if failed_count:
        logger.warning(
            "BACKUP INTEGRITY FAILURES: %s",
            ", ".join(r.filename for r in results if not r.valid),
        )
        _fire_alert(session, results)


def _fire_alert(session: Session, results: list[backup_ops.BackupVerifyResult]) -> None:
    """Dispatch a critical alert for corrupt backup files."""
    try:
        from backend.modules.alerting import compute_fingerprint, dispatch_alert
        from backend.modules.alerting.http_poster import default_poster
        from backend.modules.alerting.service import SEVERITY_CRITICAL

        failed = [r for r in results if not r.valid]
        filenames = ", ".join(r.filename for r in failed)
        fingerprint = compute_fingerprint("backup_verify_daily", filenames)
        dispatch_alert(
            session,
            severity=SEVERITY_CRITICAL,
            title="Backup integrity check failed",
            message=f"{len(failed)} backup file(s) failed verification: {filenames}",
            fingerprint=fingerprint,
            poster=default_poster(),
            details={"failed_files": [r.filename for r in failed]},
        )
    except Exception:
        logger.exception("Failed to dispatch backup integrity alert")
