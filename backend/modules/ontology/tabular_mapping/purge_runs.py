"""Durable lifecycle for worker-backed tabular mapping purge runs.

This subsystem is the first adopter of ``backend.core.runtime``, so what it
keeps and what it hands over is worth stating.

It keeps its own table, its own status literals, its domain columns
(``stage``, ``counts``, ``progress``, ``cancel_requested_at``), its admission
control and its cancellation semantics. It hands over the lease, the
heartbeat, the deadline, the stall detector, run-level progress and recovery.

Two of tonight's failures were this code path. The purge sat at ``queued``
with an empty progress blob and no error while a materialization held the
global admission lock, indistinguishable from a lost queue message: that is
now a written ``blocked_reason``. And it published six progress calls for a
whole run, with nothing at all across the longest stretch of it, so a purge
grinding through batched deletes and a purge wedged on a lock looked
identical: progress is now per stage against a declared total, and silence
past the declared window becomes ``stalled``.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Callable

from sqlalchemy import text, update
from sqlmodel import Session, col, select

from backend.core.runtime import (
    FAILURE_ERROR,
    Claimed,
    ClaimResult,
    Refused,
    adopt_run,
    cancel_run,
    claim_run,
    complete_run,
    fail_run,
    refuse_claim,
    report_progress,
)
from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
)
from backend.models.tables.tabular_ontology_purge import (
    MAPPING_PURGE_SCOPES,
    MAPPING_PURGE_STATUSES,
    TabularOntologyMappingPurgeRun,
)
from backend.modules.ontology.tabular_mapping.purge_preview import (
    assert_reviewed_mapping_purge_preview_current,
)
from backend.modules.ontology.tabular_mapping.purge_run_kind import (
    MAPPING_PURGE_RUN_KIND,
    dispatch_mapping_purge_run,
)
from backend.modules.ontology.tabular_mapping.writer_admission import (
    BLOCKED_BEHIND_MATERIALIZATION as BLOCKED_BEHIND_MATERIALIZATION,
)
from backend.modules.ontology.tabular_mapping.writer_admission import (
    BLOCKED_BEHIND_PURGE as BLOCKED_BEHIND_PURGE,
)
from backend.modules.ontology.tabular_mapping.writer_admission import (
    purge_admission_blocker,
)

logger = logging.getLogger(__name__)

#: Kept as module constants because existing callers import them. They are
#: now derived from the vocabulary rather than hand-written, so the new
#: ``stalled`` literal cannot go missing from one of them.
ACTIVE_STATUSES = MAPPING_PURGE_STATUSES.active
TERMINAL_STATUSES = MAPPING_PURGE_STATUSES.terminal
CLAIMED_STATUSES = MAPPING_PURGE_STATUSES.claimed


class MappingPurgeCancelled(Exception):
    """Raised when an operator cancels a purge between bounded phases."""


#: The ordered stages a purge reports, and therefore its unit of progress.
#:
#: A purge's row counts are computed once, at the end of inspection, and then
#: republished unchanged by every later call, so they cannot be the progress
#: signal: a run that finished inspecting and then wedged would look exactly
#: like a run grinding happily through deletes. What genuinely advances is the
#: stage, so that is what ``work_units_done`` counts. The row counts stay in
#: ``counts``/``progress`` for the operator to read.
PREVIEW_STAGES: tuple[str, ...] = (
    "inspecting",
    "inspecting_contributions",
    "checking_shared_support",
    "preview_ready",
    "completed",
)
PURGE_STAGES: tuple[str, ...] = (
    "inspecting",
    "inspecting_contributions",
    "checking_shared_support",
    "deleting_provenance",
    "deleting_relationships",
    "archiving_entities",
    "finalizing",
    "completed",
)

#: A links-only purge never touches provenance or entities, so it has no
#: stage for either.
LINK_PURGE_STAGES: tuple[str, ...] = (
    "inspecting",
    "inspecting_contributions",
    "checking_shared_support",
    "deleting_relationships",
    "finalizing",
    "completed",
)


def purge_stages(*, dry_run: bool, scope: str = "all") -> tuple[str, ...]:
    if dry_run:
        return PREVIEW_STAGES
    return LINK_PURGE_STAGES if scope == "links" else PURGE_STAGES


def stage_units(stage: str, *, dry_run: bool, scope: str = "all") -> int | None:
    """How many steps are done once ``stage`` has been reported.

    Returns None for a stage the ordered list does not know, so an unexpected
    label publishes itself without pretending to be progress.
    """

    stages = purge_stages(dry_run=dry_run, scope=scope)
    try:
        return stages.index(stage) + 1
    except ValueError:
        return None


def enqueue_mapping_purge_run(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    dry_run: bool,
    scope: str = "all",
    confirm_mapping_name: str | None = None,
    preview_run_id: uuid.UUID | None = None,
) -> TabularOntologyMappingPurgeRun:
    """Create one queued preview or destructive purge after validation.

    ``scope`` is ``all`` for every output the mapping alone supports, or
    ``links`` for only the relationships it alone supports. A destructive run
    must name a completed preview of the same scope.
    """

    if scope not in MAPPING_PURGE_SCOPES:
        raise ValueError(
            f"Unknown purge scope {scope!r}; use one of {', '.join(MAPPING_PURGE_SCOPES)}"
        )
    if mapping.status not in {"retired", "superseded", "purged"}:
        raise ValueError("Retire the mapping before previewing or purging its outputs")
    if dry_run and preview_run_id is not None:
        raise ValueError("preview_run_id is only valid for a destructive purge")
    reviewed_preview: TabularOntologyMappingPurgeRun | None = None
    if not dry_run:
        if confirm_mapping_name != mapping.name:
            raise ValueError(f'Type the exact mapping name to purge its outputs: "{mapping.name}"')
        if preview_run_id is None:
            raise ValueError("Choose the completed purge preview whose counts you reviewed")
        reviewed_preview = assert_reviewed_mapping_purge_preview_current(
            session,
            mapping=mapping,
            preview_run_id=preview_run_id,
            scope=scope,
        )
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {"lock_key": f"tabular-mapping-purge:{mapping.id}"},
    )
    existing = session.exec(
        select(TabularOntologyMappingPurgeRun)
        .where(
            col(TabularOntologyMappingPurgeRun.mapping_id) == mapping.id,
            col(TabularOntologyMappingPurgeRun.dry_run) == dry_run,
            col(TabularOntologyMappingPurgeRun.scope) == scope,
            col(TabularOntologyMappingPurgeRun.status).in_(ACTIVE_STATUSES),
        )
        .order_by(col(TabularOntologyMappingPurgeRun.created_at).desc())
        .with_for_update()
        .limit(1)
    ).first()
    if existing is not None:
        return existing
    now = utcnow()
    run = TabularOntologyMappingPurgeRun(
        tenant_id=tenant_id,
        project_id=mapping.project_id,
        project_branch_id=mapping.project_branch_id,
        mapping_id=mapping.id,
        datatable_id=mapping.datatable_id,
        mapping_name=mapping.name,
        requested_by=actor_id,
        dry_run=dry_run,
        scope=scope,
        preview_run_id=(reviewed_preview.id if reviewed_preview is not None else None),
        status="queued",
        stage="queued",
        # Stamped once, here, and never rewritten. A reclaim does not buy a
        # run more wall clock, which is the point of an absolute ceiling.
        deadline_at=MAPPING_PURGE_RUN_KIND.deadline_from(now),
        last_dispatched_at=now,
        dispatch_expires_at=now + MAPPING_PURGE_RUN_KIND.dispatch_ttl,
        dispatch_count=1,
        work_units_total=len(purge_stages(dry_run=dry_run, scope=scope)),
    )
    session.add(run)
    session.flush()
    return run


def claim_mapping_purge_run(
    session: Session,
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID | None = None,
) -> ClaimResult:
    """Take ownership of a purge, or say why this worker cannot.

    Current recovery dispatches without a token and the worker claims the run.
    ``lease_token`` only supports pre-upgrade messages still in flight during
    a rolling deploy; it must name the current legacy lease.

    The caller commits: the advisory lock this takes is transaction scoped, so
    admission and the claim land together or neither does.
    """

    blocker = purge_admission_blocker(session, run_id)
    if blocker is not None:
        return refuse_claim(session, MAPPING_PURGE_RUN_KIND, run_id, blocker)
    if lease_token is not None:
        return adopt_run(session, MAPPING_PURGE_RUN_KIND, run_id, lease_token)
    return claim_run(session, MAPPING_PURGE_RUN_KIND, run_id)


def start_mapping_purge_stage(
    session: Session,
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
) -> None:
    """Record that the claimed run has entered its first working stage.

    Separate from the claim so the claim stays a pure lifecycle transition the
    shared module owns end to end.
    """

    session.execute(
        update(TabularOntologyMappingPurgeRun)
        .where(col(TabularOntologyMappingPurgeRun.id) == run_id)
        .where(col(TabularOntologyMappingPurgeRun.lease_token) == lease_token)
        .values(stage="inspecting", started_at=utcnow()),
        execution_options={"synchronize_session": False},
    )


def assert_mapping_purge_not_cancelled(
    session: Session,
    *,
    run_id: uuid.UUID,
) -> None:
    """Raise if an operator asked this purge to stop.

    Read separately from the progress write on purpose. Folding a cancel probe
    into a telemetry write means a swallowed telemetry failure silently drops
    the cancellation with it.
    """

    state = session.exec(
        select(
            col(TabularOntologyMappingPurgeRun.status),
            col(TabularOntologyMappingPurgeRun.cancel_requested_at),
        ).where(col(TabularOntologyMappingPurgeRun.id) == run_id)
    ).first()
    if state is None:
        raise MappingPurgeCancelled(f"purge run {run_id} no longer exists")
    status, cancel_requested_at = state
    if status not in CLAIMED_STATUSES:
        raise MappingPurgeCancelled(f"purge run {run_id} is no longer active")
    if cancel_requested_at is not None:
        raise MappingPurgeCancelled(f"purge run {run_id} was cancelled by an operator")


def record_mapping_purge_progress(
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    stage: str,
    dry_run: bool,
    scope: str = "all",
    counts: dict[str, int] | None = None,
    session_factory: Callable[[], Any],
) -> None:
    """Publish one stage of a purge from a short side transaction.

    Fenced: a worker whose lease has moved on learns it here, at the next
    stage it reaches, rather than continuing to delete rows on behalf of a run
    somebody else owns.
    """

    values: dict[str, Any] = {}
    if counts is not None:
        values["counts"] = counts
        values["progress"] = {"phase": stage, "counts_discovered": sum(counts.values())}
    report_progress(
        MAPPING_PURGE_RUN_KIND,
        run_id,
        lease_token=lease_token,
        done=stage_units(stage, dry_run=dry_run, scope=scope),
        total=len(purge_stages(dry_run=dry_run, scope=scope)),
        stage=stage,
        values=values or None,
        session_factory=session_factory,
    )


def complete_mapping_purge_run(
    session: Session,
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    counts: dict[str, int],
    dry_run: bool,
    scope: str = "all",
) -> None:
    """Record success, fenced, in the caller's transaction.

    Deliberately not a side session: it commits with the deletes it reports,
    so there is no window in which the rows are gone and the run still reads
    ``running``. The unfenced version of this write could stamp ``completed``
    over a run the sweep had already cancelled.
    """

    stages = purge_stages(dry_run=dry_run, scope=scope)
    complete_run(
        session,
        MAPPING_PURGE_RUN_KIND,
        run_id,
        lease_token=lease_token,
        status="completed",
        values={
            "stage": "completed",
            "counts": counts,
            "progress": {"phase": "completed", "counts_discovered": sum(counts.values())},
            "work_units_done": len(stages),
            "work_units_total": len(stages),
        },
    )


def fail_mapping_purge_run(
    session: Session,
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    message: str,
    failure_kind: str = FAILURE_ERROR,
) -> None:
    fail_run(
        session,
        MAPPING_PURGE_RUN_KIND,
        run_id,
        lease_token=lease_token,
        error=message,
        failure_kind=failure_kind,
        values={"stage": "failed"},
    )


def cancel_mapping_purge_run(
    session: Session,
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
) -> None:
    cancel_run(
        session,
        MAPPING_PURGE_RUN_KIND,
        run_id,
        lease_token=lease_token,
        status="cancelled",
        values={"stage": "cancelled"},
    )


def request_mapping_purge_cancellation(
    session: Session,
    *,
    run: TabularOntologyMappingPurgeRun,
    actor_id: uuid.UUID | None,
) -> TabularOntologyMappingPurgeRun:
    if run.status not in ACTIVE_STATUSES:
        return run
    now = utcnow()
    run.cancel_requested_at = now
    run.cancel_requested_by = actor_id
    if run.status in MAPPING_PURGE_STATUSES.queued:
        run.status = "cancelled"
        run.stage = "cancelled"
        run.completed_at = now
        run.lease_token = None
        run.lease_expires_at = None
    session.add(run)
    session.flush()
    return run


def finalize_stale_mapping_purge_cancellations(session: Session) -> int:
    """Close out runs whose worker died after an operator asked them to stop.

    Subsystem policy, not lifecycle: the shared sweep refuses to re-dispatch a
    run with a pending cancellation, and this is what then ends it. Bounded by
    ``reclaim_grace`` for the same reason the sweep is. A worker inside a long
    statement is alive, and terminalizing the row under it is what let a
    concurrent run take the single-flight slot while deletes were still
    committing.
    """

    now = utcnow()
    lease_expires = col(TabularOntologyMappingPurgeRun.lease_expires_at)
    result = session.execute(
        update(TabularOntologyMappingPurgeRun)
        .where(col(TabularOntologyMappingPurgeRun.status).in_(CLAIMED_STATUSES))
        .where(col(TabularOntologyMappingPurgeRun.cancel_requested_at).is_not(None))
        .where(
            lease_expires.is_(None) | (lease_expires < now - MAPPING_PURGE_RUN_KIND.reclaim_grace)
        )
        .values(
            status="cancelled",
            stage="cancelled",
            completed_at=now,
            lease_token=None,
            lease_expires_at=None,
            blocked_reason=None,
        ),
        execution_options={"synchronize_session": False},
    )
    session.flush()
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


__all__ = [
    "ACTIVE_STATUSES",
    "BLOCKED_BEHIND_MATERIALIZATION",
    "BLOCKED_BEHIND_PURGE",
    "CLAIMED_STATUSES",
    "LINK_PURGE_STAGES",
    "MAPPING_PURGE_RUN_KIND",
    "PREVIEW_STAGES",
    "PURGE_STAGES",
    "TERMINAL_STATUSES",
    "Claimed",
    "MappingPurgeCancelled",
    "Refused",
    "assert_mapping_purge_not_cancelled",
    "cancel_mapping_purge_run",
    "claim_mapping_purge_run",
    "complete_mapping_purge_run",
    "dispatch_mapping_purge_run",
    "enqueue_mapping_purge_run",
    "fail_mapping_purge_run",
    "finalize_stale_mapping_purge_cancellations",
    "purge_stages",
    "record_mapping_purge_progress",
    "request_mapping_purge_cancellation",
    "stage_units",
    "start_mapping_purge_stage",
]
