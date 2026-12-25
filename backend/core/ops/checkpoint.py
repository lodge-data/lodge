"""
Checkpoint and resume for long-running pipelines.

Every N items, the pipeline writes a checkpoint to the database.
If the process crashes, it can resume from the last checkpoint.
"""

import hashlib
import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlmodel import Session

from backend.core.ontology.branch_preflight import preflight_branch_writes
from backend.models.pipelines.pipeline_runs import PipelineRun

logger = logging.getLogger(__name__)

_PIPELINE_TYPE_MAX_LENGTH = 64
_PIPELINE_TYPE_HASH_LENGTH = 12
_PIPELINE_TYPE_SEPARATOR = ":"


def _normalize_pipeline_type(pipeline_type: str) -> str:
    """Return the DB-safe identity for a checkpoint pipeline type."""
    if len(pipeline_type) <= _PIPELINE_TYPE_MAX_LENGTH:
        return pipeline_type

    digest = hashlib.sha256(pipeline_type.encode("utf-8")).hexdigest()[:_PIPELINE_TYPE_HASH_LENGTH]
    prefix_length = (
        _PIPELINE_TYPE_MAX_LENGTH - len(_PIPELINE_TYPE_SEPARATOR) - _PIPELINE_TYPE_HASH_LENGTH
    )
    return f"{pipeline_type[:prefix_length]}{_PIPELINE_TYPE_SEPARATOR}{digest}"


def create_run(
    session: Session,
    project_id: uuid.UUID,
    pipeline_type: str,
    total_items: int,
    job_id: uuid.UUID | None = None,
) -> PipelineRun:
    """Create a new pipeline run.

    ``pipeline_runs`` is legacy Main-only bookkeeping with no
    ``project_branch_id`` column, so this refuses immediately inside a
    branch rather than letting the caller do its work and die at flush.
    Callers that should degrade instead of failing -- a connector sync keeps
    syncing and skips the legacy record -- ask
    ``branch_writes_permitted(("pipeline_runs",))`` first.
    """

    preflight_branch_writes(
        operation=f"Pipeline run bookkeeping for {pipeline_type!r}",
        writes=("pipeline_runs",),
        remedy=(
            "pipeline_runs predates project branches and has no branch "
            "column; the branch-scoped ingestion job carries this state "
            "instead."
        ),
    )
    stored_pipeline_type = _normalize_pipeline_type(pipeline_type)
    run = PipelineRun(
        project_id=project_id,
        pipeline_type=stored_pipeline_type,
        job_id=job_id,
        total_items=total_items,
        started_at=datetime.now(timezone.utc),
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    if stored_pipeline_type != pipeline_type:
        logger.info(
            "Created pipeline run %s (%s -> %s, %d items)",
            run.id,
            pipeline_type,
            stored_pipeline_type,
            total_items,
        )
    else:
        logger.info("Created pipeline run %s (%s, %d items)", run.id, pipeline_type, total_items)
    return run


def get_or_create_run(
    session: Session,
    project_id: uuid.UUID,
    pipeline_type: str,
    total_items: int,
    job_id: uuid.UUID | None = None,
    resume_key: str | None = None,
) -> PipelineRun:
    """Find an incomplete run for this project/pipeline_type, or create a new one.

    When resume_key is provided, resumes any run with a matching resume_key
    in its checkpoint, regardless of total_items. The total is updated to
    reflect the current dataset (since pipelines like dedup re-derive their
    candidate set on each run, after merges have changed the underlying data).

    When resume_key is None, always creates a new run. Used for pipelines
    where resume doesn't make sense (single-item operations).
    """
    from sqlmodel import col, select

    if resume_key is None:
        return create_run(session, project_id, pipeline_type, total_items, job_id=job_id)

    stored_pipeline_type = _normalize_pipeline_type(pipeline_type)

    # "cancelled" runs are intentionally excluded: a user cancel must not
    # be silently un-cancelled when the same project re-triggers extraction
    # with a matching resume_key. Continuing a cancelled run is an explicit
    # user action through the /resume endpoint, which flips the row back to
    # "running" before dispatching so the scan below still picks it up.
    existing_runs = session.exec(
        select(PipelineRun)
        .where(
            PipelineRun.project_id == project_id,
            PipelineRun.pipeline_type == stored_pipeline_type,
            PipelineRun.status.in_(["running", "partial"]),  # type: ignore[attr-defined]
        )
        .order_by(col(PipelineRun.created_at).desc())
    ).all()

    for run in existing_runs:
        cp = run.last_checkpoint or {}
        if cp.get("resume_key") == resume_key:
            logger.info(
                "Resuming pipeline run %s (checkpoint: %s, new total: %d)",
                run.id,
                run.last_checkpoint,
                total_items,
            )
            run.status = "running"
            run.total_items = total_items
            if job_id is not None:
                run.job_id = job_id
            session.add(run)
            session.commit()
            session.refresh(run)
            return run

    new_run = create_run(session, project_id, pipeline_type, total_items, job_id=job_id)
    new_run.last_checkpoint = {"resume_key": resume_key}
    session.add(new_run)
    session.commit()
    session.refresh(new_run)
    return new_run


def checkpoint(
    session: Session,
    run: PipelineRun,
    next_index: int,
    extra: dict | None = None,
) -> None:
    """Write a checkpoint. On resume, processing starts from next_index.

    Preserves any existing keys (like resume_key) in last_checkpoint.
    """
    cp = dict(run.last_checkpoint) if run.last_checkpoint else {}
    cp["next_index"] = next_index
    if extra:
        cp.update(extra)
    run.last_checkpoint = cp
    run.checkpoint_at = datetime.now(timezone.utc)
    started_at = run.started_at
    if started_at is not None and started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    run.elapsed_seconds = (
        (datetime.now(timezone.utc) - started_at).total_seconds() if started_at else 0
    )
    session.add(run)
    session.commit()


def get_resume_index(run: PipelineRun) -> int:
    """Get the index to resume from (0 if no checkpoint)."""
    if run.last_checkpoint:
        return run.last_checkpoint.get("next_index", 0)
    return 0


def update_progress(
    session: Session,
    run: PipelineRun,
    processed: int = 0,
    skipped: int = 0,
    failed: int = 0,
) -> None:
    """Update progress counters."""
    run.processed_items = processed
    run.skipped_items = skipped
    run.failed_items = failed
    session.add(run)
    session.commit()


def update_metrics(
    session: Session,
    run: PipelineRun,
    metrics: dict,
) -> None:
    """Update metrics (merges with existing)."""
    current = dict(run.metrics) if run.metrics else {}
    current.update(metrics)
    if run.total_items > 0:
        current["completion_pct"] = round(
            (run.processed_items + run.skipped_items + run.failed_items) / run.total_items * 100,
            1,
        )
    run.metrics = current
    session.add(run)
    session.commit()


def complete_run(
    session: Session,
    run: PipelineRun,
    status: str = "complete",
) -> None:
    """Mark a running run as complete, failed, partial, or cancelled.

    Refuses to overwrite a run that already left the ``running`` state.
    Without this guard a user-initiated cancel racing with a worker that
    finishes its current batch would be silently reverted when the
    worker's ``__exit__`` calls ``complete_run(status="complete")``.
    """
    if run.status != "running":
        logger.info(
            "Skipping complete_run for %s: already in terminal state %s",
            run.id,
            run.status,
        )
        return
    run.status = status
    run.completed_at = datetime.now(timezone.utc)
    if run.started_at:
        started_at = run.started_at
        if started_at.tzinfo is None:
            started_at = started_at.replace(tzinfo=timezone.utc)
        run.elapsed_seconds = (run.completed_at - started_at).total_seconds()
    session.add(run)
    session.commit()
    logger.info(
        "Pipeline run %s %s: %d processed, %d skipped, %d failed in %.0fs",
        run.id,
        status,
        run.processed_items,
        run.skipped_items,
        run.failed_items,
        run.elapsed_seconds,
    )


def reap_zombie_runs(session: Session, max_idle_minutes: int = 10) -> int:
    """Mark stalled 'running' pipeline runs as failed.

    A run is considered stalled if it has been in 'running' state but has
    not written a checkpoint in `max_idle_minutes`. This catches workers
    that died between checkpoints (OOM, restarts, network blips) without
    leaving zombie runs that can never be cancelled or resumed.

    Returns the number of runs reaped.
    """
    from sqlalchemy import or_
    from sqlmodel import select

    cutoff = datetime.now(timezone.utc) - timedelta(minutes=max_idle_minutes)
    # A run is stale if its last checkpoint is older than the cutoff,
    # OR it never wrote a checkpoint and started_at is older than the cutoff
    # (e.g. worker died before the first batch).
    stale_runs = session.exec(
        select(PipelineRun).where(
            PipelineRun.status == "running",
            or_(
                PipelineRun.checkpoint_at < cutoff,
                # type: ignore[arg-type]
                (PipelineRun.checkpoint_at == None)  # noqa: E711
                & (PipelineRun.started_at < cutoff),
            ),
        )
    ).all()

    count = 0
    for run in stale_runs:
        errors = list(run.error_log or [])
        errors.append(
            {
                "item": "_reaper",
                "error": f"Worker stalled (no checkpoint in {max_idle_minutes} minutes)",
                "at": datetime.now(timezone.utc).isoformat(),
            }
        )
        run.error_log = errors[-1000:]
        run.status = "failed"
        run.completed_at = datetime.now(timezone.utc)
        session.add(run)
        count += 1
        logger.warning("Reaped zombie pipeline run %s (%s)", run.id, run.pipeline_type)

    if count > 0:
        session.commit()

    return count


def log_error(
    session: Session,
    run: PipelineRun,
    item_id: str,
    error: str,
) -> None:
    """Append an error to the run's error log.

    Does NOT increment failed_items -- callers must call update_progress()
    with the authoritative failure count.
    """
    errors = list(run.error_log) if run.error_log else []
    errors.append(
        {
            "item": item_id,
            "error": error[:500],
            "at": datetime.now(timezone.utc).isoformat(),
        }
    )
    run.error_log = errors[-1000:]
    session.add(run)
    session.commit()
