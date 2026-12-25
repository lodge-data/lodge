"""Scheduled backup task.

Runs pg_dump via the existing `backup_ops.create_backup()` helper and
records a `backup.scheduled` audit event. The dump lands in the configured
snapshot store, same as manual admin-UI backups. With the Azure store it is
streamed straight to a blob; the sweep, adoption, and space-reclaim steps
below act on local files only and do nothing there.

Local dumps are written as ``*.partial`` and renamed only when complete, so a run
killed mid-dump (a deploy restarting the scheduler) leaves nothing that looks
like a backup. Each run first sweeps stale partials, adopts pre-marker dumps
that the audit log proves finished, then makes room for the next dump,
deleting unverified files first and the oldest complete dumps only when the
estimated size (taken from complete dumps alone) does not fit. Without that, a full volume
fails the dump and the post-dump purge never runs, so the backup system
stays wedged exactly when it is needed most.

After a successful dump the task applies the configured retention_count:
the N most recent backup files are kept, older ones are deleted.
Retention purge failures are best-effort (logged, not fatal) so a
single unreadable file can never prevent future backups from running.

The task is registered ``runs_on_worker``: the scheduler tick only claims
the nightly slot and enqueues it, and a ``maintenance`` worker runs this
handler. A dump of tens of GB takes over an hour, and inline it held the
scheduler tick (every periodic task and connector sync) for all of it.
"""

from __future__ import annotations

import logging

from sqlmodel import Session, col, select

import backend.core.ops.backup as backup_ops
from backend.core.ops.audit_log import record_event
from backend.models.audit.logs import AuditLog

logger = logging.getLogger(__name__)


def _get_retention_count(session: Session) -> int:
    """Return the global retention_count from DB config, falling back to 7.

    Scoped to ``tenant_id IS NULL`` on purpose. This task takes one dump of
    the whole cluster, so the global row is the one that governs it; an
    unfiltered ``limit(1)`` would happily return some tenant's override and
    apply that tenant's retention to everybody's backups.
    """
    from backend.models.operations.backup_schedules import BackupScheduleConfig

    row = session.scalars(
        select(BackupScheduleConfig).where(col(BackupScheduleConfig.tenant_id).is_(None))
    ).one_or_none()
    return row.retention_count if row is not None else 7


#: Audit events that record a dump finishing, each carrying ``size_bytes``.
_COMPLETION_EVENT_TYPES = ("backup.scheduled", "backup.create", "backup.upload")


def _adopt_recorded_backups(session: Session) -> list[str]:
    """Mark pre-marker dumps that the audit log proves were written in full.

    Dumps taken before completion markers existed would otherwise all read as
    unverified, leaving the size estimate empty and a full volume wedged until
    the next success. A success event whose recorded size equals the file's
    size is proof the dump finished: a truncated file cannot match it.
    """
    names = backup_ops.unverified_backup_filenames()
    if not names:
        return []
    rows = session.execute(
        select(AuditLog.target_id, AuditLog.details).where(
            col(AuditLog.event_type).in_(_COMPLETION_EVENT_TYPES),
            col(AuditLog.outcome) == "success",
            col(AuditLog.target_type) == "backup",
            col(AuditLog.target_id).in_(names),
        )
    ).all()
    recorded: dict[str, set[int]] = {}
    for target_id, details in rows:
        size = (details or {}).get("size_bytes")
        if target_id and isinstance(size, int) and not isinstance(size, bool):
            recorded.setdefault(target_id, set()).add(size)
    return backup_ops.adopt_recorded_backups(recorded)


def run_scheduled_backup(session: Session) -> None:
    """Create a backup, apply retention, and write a scheduled audit event.

    Raises on pg_dump failure so the scheduler records last_status=failure
    with a truncated error message in scheduled_task_state.  Retention
    purge happens AFTER the new file is written so the count always
    reflects the post-backup set (i.e. retention_count=1 keeps only the
    most-recent file, which is the one just created).
    """
    # ``run_task`` refreshes its state immediately before invoking the handler,
    # which leaves this session holding a database connection. Release it before
    # the potentially hour-long pg_dump so Azure/Postgres idle connection limits
    # cannot invalidate the task transaction while the subprocess runs.
    retention_count = _get_retention_count(session)
    try:
        adopted = _adopt_recorded_backups(session)
    except Exception:  # noqa: BLE001 -- unverified files are then simply not trusted
        logger.exception("Could not adopt previously recorded backups; continuing")
        session.rollback()
        adopted = []
    if adopted:
        logger.info(
            "Marked %d earlier backup(s) complete from audit records: %s",
            len(adopted),
            ", ".join(adopted),
        )
    session.commit()

    # No other scheduled run can be writing: the claim is taken under the task
    # row lock, an in-flight run skips the next claim, and a redelivered worker
    # message finds its claim already started. A manual admin backup can
    # overlap, so only partials idle past the dump timeout go.
    swept = backup_ops.sweep_stale_partials()

    # Make room before the dump, not after it. pg_dump writes alongside the
    # files it might have to displace, so on a full volume it fails and takes
    # the retention purge down with it -- the purge only runs on success.
    try:
        reclaimed = backup_ops.reclaim_space_for_backup()
    except Exception:  # noqa: BLE001 -- never let housekeeping stop a backup
        logger.exception("Could not reclaim space before backup; dumping anyway")
        reclaimed = []
    if reclaimed:
        logger.warning(
            "Reclaimed space for the next dump by removing %d old backup(s): %s",
            len(reclaimed),
            ", ".join(reclaimed),
        )

    try:
        info = backup_ops.create_backup()
    except Exception as exc:
        record_event(
            session=session,
            event_type="backup.scheduled",
            outcome="failure",
            actor=None,
            actor_email="scheduler",
            target_type="backup",
            details={"error": str(exc)[:500], "reclaimed": reclaimed, "swept": swept},
        )
        raise

    logger.info("Scheduled backup complete: %s (%d bytes)", info.filename, info.size_bytes)

    deleted = backup_ops.apply_retention(retention_count)
    if deleted:
        logger.info(
            "Retention purge removed %d backup(s) beyond count=%d: %s",
            len(deleted),
            retention_count,
            ", ".join(deleted),
        )

    record_event(
        session=session,
        event_type="backup.scheduled",
        actor=None,
        actor_email="scheduler",
        target_type="backup",
        target_id=info.filename,
        details={
            "size_bytes": info.size_bytes,
            "retention_count": retention_count,
            "purged": deleted,
            "reclaimed": reclaimed,
            "swept": swept,
            "adopted": adopted,
        },
    )
