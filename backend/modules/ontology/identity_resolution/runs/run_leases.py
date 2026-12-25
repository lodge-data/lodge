"""Fenced renewable leases and stale-run discovery for resolution workers."""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import timedelta
from typing import Any, cast

from sqlalchemy import delete, func, update
from sqlalchemy.engine import CursorResult
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.knowledge.entity_resolution_checkpoints import (
    EntityResolutionRunLease,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_CANCELLING,
    RESOLUTION_RUN_FAILED,
    RESOLUTION_RUN_QUEUED,
    RESOLUTION_RUN_RUNNING,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.runs.cycle_child_lifecycle import (
    interrupt_active_cycle_children,
    terminalize_active_cycle_children,
)

LEASE_TTL = timedelta(minutes=5)
HEARTBEAT_INTERVAL_SECONDS = 30.0
# A lease only expires when its worker died without handing the run back
# (OOM kill, SIGKILL, host loss). A graceful shutdown deletes the lease, so
# this counts consecutive unclean deaths. Past it, redispatching only repeats
# the same death, so the run fails with the reason instead.
MAX_UNCLEAN_EXECUTION_ATTEMPTS = 3
CRASH_LOOP_RECOVERY_REASON = "worker_crash_loop"
logger = logging.getLogger(__name__)
SessionFactory = Callable[[], AbstractContextManager[Session]]


def _is_inline_cycle_run(run: EntityResolutionRun) -> bool:
    cycle = dict((run.metadata_json or {}).get("resolution_cycle") or {})
    return bool(str(cycle.get("cycle_run_id") or "").strip())


class ResolutionRunLeaseLost(RuntimeError):
    """The worker no longer owns the fenced execution lease."""


def claim_resolution_run(
    session: Session,
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    recovery_reservation_token: uuid.UUID | None = None,
) -> EntityResolutionRun | None:
    """Claim a run, atomically consuming an optional recovery reservation."""

    now = utcnow()
    run = session.get(EntityResolutionRun, run_id, with_for_update=True)
    if (
        run is None
        or run.status not in {RESOLUTION_RUN_QUEUED, RESOLUTION_RUN_RUNNING}
        or _is_inline_cycle_run(run)
    ):
        session.rollback()
        return None
    lease = session.get(EntityResolutionRunLease, run_id, with_for_update=True)
    if recovery_reservation_token is not None:
        if (
            lease is None
            or lease.expires_at <= now
            or lease.lease_token != recovery_reservation_token
        ):
            session.rollback()
            return None
        # Rotate the delivery reservation to the execution token. This makes
        # duplicate messages carrying the same reservation durable no-ops.
        lease.lease_token = lease_token
        lease.claimed_at = now
        lease.heartbeat_at = now
        lease.expires_at = now + LEASE_TTL
        lease.attempt_count += 1
        session.add(lease)
        interrupt_active_cycle_children(
            session,
            root_run=run,
            reason="recovery_reservation_adopted",
        )
        session.commit()
        session.refresh(run)
        return run
    if lease is not None and lease.expires_at > now:
        session.rollback()
        return None
    attempt_count = (lease.attempt_count + 1) if lease is not None else 1
    if lease is None:
        lease = EntityResolutionRunLease(
            run_id=run_id,
            lease_token=lease_token,
            claimed_at=now,
            heartbeat_at=now,
            expires_at=now + LEASE_TTL,
            attempt_count=attempt_count,
        )
    else:
        lease.lease_token = lease_token
        lease.claimed_at = now
        lease.heartbeat_at = now
        lease.expires_at = now + LEASE_TTL
        lease.attempt_count = attempt_count
    session.add(lease)
    interrupt_active_cycle_children(
        session,
        root_run=run,
        reason="expired_lease_reclaimed",
    )
    session.commit()
    session.refresh(run)
    return run


def _recovery_progress(
    progress: dict[str, Any] | None,
    *,
    reason: str,
    dispatch_count: int | None = None,
) -> dict[str, Any]:
    payload = dict(progress or {})
    detail = dict(payload.get("detail") or {})
    detail.update({"execution_state": "recovering", "recovery_reason": reason})
    if dispatch_count is not None:
        detail["recovery_dispatch_count"] = dispatch_count
    payload["detail"] = detail
    payload["updated_at"] = utcnow().isoformat()
    return payload


def handoff_interrupted_resolution_run(
    session: Session,
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
) -> None:
    """Return one interrupted owned attempt to the durable queue."""

    # Every claim/recovery transition locks run then lease. Keep that order
    # here too so a scheduler reservation cannot deadlock a shutdown handoff.
    run = session.get(EntityResolutionRun, run_id, with_for_update=True)
    lease = session.exec(
        select(EntityResolutionRunLease)
        .where(col(EntityResolutionRunLease.run_id) == run_id)
        .where(col(EntityResolutionRunLease.lease_token) == lease_token)
        .with_for_update()
    ).one_or_none()
    if lease is None or run is None or run.status not in {
        RESOLUTION_RUN_QUEUED,
        RESOLUTION_RUN_RUNNING,
    }:
        session.rollback()
        raise ResolutionRunLeaseLost(f"resolution run {run_id} lease was superseded")
    run.status = RESOLUTION_RUN_QUEUED
    run.progress = _recovery_progress(run.progress, reason="worker_interrupted")
    run.updated_at = utcnow()
    session.add(run)
    interrupt_active_cycle_children(
        session,
        root_run=run,
        reason="worker_interrupted",
    )
    session.delete(lease)


def reserve_resolution_run_recovery(
    session: Session,
    *,
    run_id: uuid.UUID,
    reservation_token: uuid.UUID,
) -> bool:
    """Reserve one stale run's recovery delivery and expose queued health."""

    now = utcnow()
    run = session.get(EntityResolutionRun, run_id, with_for_update=True)
    if run is None or run.status not in {RESOLUTION_RUN_QUEUED, RESOLUTION_RUN_RUNNING}:
        session.rollback()
        return False
    lease = session.get(EntityResolutionRunLease, run_id, with_for_update=True)
    if lease is not None and lease.expires_at > now:
        session.rollback()
        return False
    attempt_count = lease.attempt_count if lease is not None else 0
    if lease is None:
        lease = EntityResolutionRunLease(
            run_id=run_id,
            lease_token=reservation_token,
            claimed_at=now,
            heartbeat_at=now,
            expires_at=now + LEASE_TTL,
            attempt_count=attempt_count,
        )
    else:
        lease.lease_token = reservation_token
        lease.claimed_at = now
        lease.heartbeat_at = now
        lease.expires_at = now + LEASE_TTL
    prior_detail = dict((run.progress or {}).get("detail") or {})
    dispatch_count = int(prior_detail.get("recovery_dispatch_count") or 0) + 1
    run.status = RESOLUTION_RUN_QUEUED
    run.progress = _recovery_progress(
        run.progress,
        reason="awaiting_worker",
        dispatch_count=dispatch_count,
    )
    run.updated_at = now
    session.add(lease)
    session.add(run)
    interrupt_active_cycle_children(
        session,
        root_run=run,
        reason="stale_root_reserved",
    )
    session.commit()
    return True


def crash_loop_error_text(*, attempts: int, stage: str | None) -> str:
    return (
        f"The resolution worker stopped without finishing {attempts} times in a row"
        f" (last stage: {stage or 'unknown'}). The usual cause is the worker running out"
        " of memory. Lodge stopped retrying this run; start it again once the cause is fixed."
    )


def fail_crash_looping_resolution_run(
    session: Session,
    *,
    run_id: uuid.UUID,
) -> EntityResolutionRun | None:
    """Fail a stale run whose workers keep dying instead of redispatching it.

    Returns the failed run, flushed but not committed, so the caller can
    publish its terminal event in the same transaction. Returns ``None`` (and
    rolls back) when the run is not crash-looping, leaving recovery to
    ``reserve_resolution_run_recovery``.
    """

    now = utcnow()
    run = session.get(EntityResolutionRun, run_id, with_for_update=True)
    if run is None or run.status not in {RESOLUTION_RUN_QUEUED, RESOLUTION_RUN_RUNNING}:
        session.rollback()
        return None
    lease = session.get(EntityResolutionRunLease, run_id, with_for_update=True)
    if (
        lease is None
        or lease.expires_at > now
        or lease.attempt_count < MAX_UNCLEAN_EXECUTION_ATTEMPTS
    ):
        session.rollback()
        return None
    progress = dict(run.progress or {})
    stage = progress.get("stage")
    detail = dict(progress.get("detail") or {})
    detail.update(
        {
            "execution_state": "failed",
            "recovery_reason": CRASH_LOOP_RECOVERY_REASON,
            "unclean_attempts": lease.attempt_count,
            "last_stage": stage,
        }
    )
    run.status = RESOLUTION_RUN_FAILED
    run.completed_at = now
    run.updated_at = now
    run.error_text = crash_loop_error_text(
        attempts=lease.attempt_count,
        stage=str(stage) if stage else None,
    )
    run.progress = {
        **progress,
        "stage": RESOLUTION_RUN_FAILED,
        "detail": detail,
        "updated_at": now.isoformat(),
    }
    session.add(run)
    # The root is terminal, so its passes fail outright: nothing will resume them.
    terminalize_active_cycle_children(
        session,
        root_run=run,
        status=RESOLUTION_RUN_FAILED,
        error_text=run.error_text,
        execution_state="failed",
        recovery_reason=CRASH_LOOP_RECOVERY_REASON,
    )
    session.delete(lease)
    session.flush()
    logger.error(
        "Resolution run %s failed after %d unclean worker exits at stage %s; not redispatching",
        run.id,
        lease.attempt_count,
        stage,
    )
    return run


def heartbeat_resolution_run(
    session: Session,
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
) -> None:
    now = utcnow()
    result = cast(
        CursorResult[Any],
        session.execute(
            update(EntityResolutionRunLease)
            .where(EntityResolutionRunLease.run_id == run_id)  # type: ignore[arg-type]
            .where(EntityResolutionRunLease.lease_token == lease_token)  # type: ignore[arg-type]
            .values(heartbeat_at=now, expires_at=now + LEASE_TTL, updated_at=now)
        ),
    )
    if result.rowcount != 1:
        session.rollback()
        raise ResolutionRunLeaseLost(f"resolution run {run_id} lease was superseded")
    session.commit()


def assert_resolution_run_lease(
    session: Session,
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
) -> None:
    # A losing pass can have terminal child/root writes staged in its ORM
    # session. Never let this ownership read autoflush them before discovering
    # that a recovery reservation already replaced its token.
    with session.no_autoflush:
        owned = session.exec(
            select(EntityResolutionRunLease.run_id)
            .where(col(EntityResolutionRunLease.run_id) == run_id)
            .where(col(EntityResolutionRunLease.lease_token) == lease_token)
            .where(col(EntityResolutionRunLease.expires_at) > utcnow())
        ).one_or_none()
    if owned is None:
        raise ResolutionRunLeaseLost(f"resolution run {run_id} lease was superseded")


def release_resolution_run_lease(
    session: Session,
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
) -> None:
    session.execute(
        delete(EntityResolutionRunLease)
        .where(EntityResolutionRunLease.run_id == run_id)  # type: ignore[arg-type]
        .where(EntityResolutionRunLease.lease_token == lease_token)  # type: ignore[arg-type]
    )
    session.commit()


def stale_resolution_run_ids(
    session: Session,
    *,
    statuses: tuple[str, ...] = (RESOLUTION_RUN_QUEUED, RESOLUTION_RUN_RUNNING),
    limit: int = 100,
    exclude_inline_cycle_runs: bool = True,
) -> list[uuid.UUID]:
    """Return runs in ``statuses`` that have no live worker lease."""

    now = utcnow()
    statement = (
        select(EntityResolutionRun.id)
        .outerjoin(
            EntityResolutionRunLease,
            col(EntityResolutionRunLease.run_id) == col(EntityResolutionRun.id),
        )
        .where(col(EntityResolutionRun.status).in_(statuses))
    )
    if exclude_inline_cycle_runs:
        statement = statement.where(
            func.jsonb_extract_path_text(
                EntityResolutionRun.metadata_json,
                "resolution_cycle",
                "cycle_run_id",
            ).is_(None)
        )
    statement = (
        statement.where(
            (col(EntityResolutionRunLease.run_id).is_(None))
            | (col(EntityResolutionRunLease.expires_at) <= now)
        )
        .order_by(col(EntityResolutionRun.updated_at))
        .limit(limit)
    )
    return list(session.exec(statement).all())


def stale_cancelling_resolution_run_ids(session: Session, *, limit: int = 100) -> list[uuid.UUID]:
    """Return cancellation requests whose worker lease is no longer live."""

    return stale_resolution_run_ids(
        session,
        statuses=(RESOLUTION_RUN_CANCELLING,),
        limit=limit,
        exclude_inline_cycle_runs=False,
    )


@contextmanager
def maintain_resolution_run_lease(
    *,
    session_factory: SessionFactory,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
) -> Iterator[None]:
    """Renew a lease while expensive model/SQL calls are in flight."""

    stopped = threading.Event()

    def _heartbeat() -> None:
        while not stopped.wait(HEARTBEAT_INTERVAL_SECONDS):
            try:
                with session_factory() as heartbeat_session:
                    heartbeat_resolution_run(
                        heartbeat_session,
                        run_id=run_id,
                        lease_token=lease_token,
                    )
            except ResolutionRunLeaseLost:
                logger.warning("resolution run %s lease was superseded", run_id)
                return
            except Exception:
                logger.warning(
                    "failed to renew resolution run %s lease",
                    run_id,
                    exc_info=True,
                )

    thread = threading.Thread(
        target=_heartbeat,
        name=f"resolution-lease-{run_id}",
        daemon=True,
    )
    thread.start()
    try:
        yield
    finally:
        stopped.set()
        thread.join(timeout=HEARTBEAT_INTERVAL_SECONDS + 1)


__all__ = [
    "ResolutionRunLeaseLost",
    "assert_resolution_run_lease",
    "claim_resolution_run",
    "crash_loop_error_text",
    "fail_crash_looping_resolution_run",
    "heartbeat_resolution_run",
    "handoff_interrupted_resolution_run",
    "maintain_resolution_run_lease",
    "release_resolution_run_lease",
    "reserve_resolution_run_recovery",
    "stale_cancelling_resolution_run_ids",
    "stale_resolution_run_ids",
]
