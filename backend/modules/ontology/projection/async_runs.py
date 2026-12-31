"""Admission and progress for worker-backed tabular materialization.

The shared runtime owns leases, fencing, deadlines and recovery. This module
owns mapping admission, input reuse, cancellation and phase progress.
Progress uses short side-transactions; cancellation remains a predicate on
checkpoint updates, with diagnostic reads only after a rejected update.
"""

from __future__ import annotations

import json
import logging
import uuid
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.runtime import (
    Claimed,
    ClaimResult,
    Refused,
    RunLeaseHandle,
    RunLeaseLost,
    adopt_run,
    claim_run,
    complete_run,
    refuse_claim,
    run_lease,
)
from backend.core.runtime import fail_run as fail_run_fenced
from backend.models.base import utcnow
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    MATERIALIZATION_RUN_STATUSES,
    TabularMaterializationRunCursor,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.fair_queue import (
    defer_for_fair_turn,
    fair_turn_holder,
    forget_turn_decision,
)
from backend.modules.ontology.projection.materialization_baseline import (
    RELATIONSHIP_REFRESH_OPTION,
    not_superseded_attempt,
    require_active_rebuild,
)
from backend.modules.ontology.projection.materialization_baseline import (
    run_matches_current_materialization_request as _run_matches_current_materialization_request,
)
from backend.modules.ontology.projection.materialization_dependencies import (
    relationship_dependency_fingerprint,
)
from backend.modules.ontology.projection.materialization_deterministic_failure import (
    DETERMINISTIC_FAILURE_OPTION,
    deterministic_failure_option,
)
from backend.modules.ontology.projection.materialization_health import (
    materialization_run_health,
    run_is_stalled,
)
from backend.modules.ontology.projection.materialization_progress import (
    MaterializationCancelled,
    MaterializationProgress,
    check_cancellation,
    record_progress,
)
from backend.modules.ontology.projection.materialization_run_cancellation import (
    cancel_delivered_run_of_inactive_mapping,
    cancel_run,
    lock_mapping_admission,
    request_run_cancellation,
    require_automatic_refresh_allowed,
)
from backend.modules.ontology.projection.materialization_run_kind import (
    MATERIALIZATION_RUN_KIND,
)
from backend.modules.ontology.projection.materialization_semantics import (
    output_inputs_changed,
    stamp_relationship_semantics,
)
from backend.modules.ontology.tabular_mapping.writer_admission import (
    BLOCKED_DATATABLE_ADMISSION as BLOCKED_DATATABLE_ADMISSION,
)
from backend.modules.ontology.tabular_mapping.writer_admission import (
    BLOCKED_DEPENDENCY_ADMISSION as BLOCKED_DEPENDENCY_ADMISSION,
)
from backend.modules.ontology.tabular_mapping.writer_admission import (
    BLOCKED_PROJECT_ADMISSION as BLOCKED_PROJECT_ADMISSION,
)
from backend.modules.ontology.tabular_mapping.writer_admission import (
    materialization_admission_blocker,
)

logger = logging.getLogger(__name__)

RUN_KIND = MATERIALIZATION_RUN_KIND
POST_COMMIT_MATERIALIZATION_DISPATCHES = "post_commit_materialization_dispatches"

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_STALLED = "stalled"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"
#: Includes ``stalled``: a stalled run still holds its lease, still has a
#: worker, and must still block a second materialization of the same mapping.
ACTIVE_STATUSES = MATERIALIZATION_RUN_STATUSES.active

# Stages surfaced to the UI, in execution order.
STAGE_QUEUED = "queued"
STAGE_READING_ROWS = "reading_rows"

#: Kept for tests/introspection; the claim path reads the setting.
PROJECT_ADMISSION_CONCURRENCY = 3


def enqueue_materialization_run(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    include_inferred_relationships: bool = False,
    force_rebuild: bool = False,
    cache_repair_only: bool = False,
    trigger_kind: str = "manual",
    materialization_context: dict[str, Any] | None = None,
    relationship_refresh: bool = False,
) -> TabularOntologyMaterializationRun:
    """Queue new inputs or reuse matching work under the mapping admission lock.

    Active requests coalesce. Matching completed parents retain their outputs;
    only their failed, certified property-index dependency may be recovered.
    A forced rebuild remains an explicit new materialization request, and so
    does a relationship refresh (``relationship_refresh``), which keeps the
    latest completed run's entities and re-resolves only its relationships.
    """
    from backend.modules.ontology.tabular_mapping.materialization.cache_repair import (
        CACHE_REPAIR_PARENT,
        cache_output_parent,
        cache_repair_baseline,
        can_repair_cache,
    )
    from backend.modules.ontology.tabular_mapping.materialization.relationship_refresh import (
        relationship_refresh_base,
        require_relationship_refresh_parent,
    )
    from backend.modules.ontology.tabular_mapping.materialization.schema_repair import (
        refresh_compatible_schema_fingerprint,
    )
    from backend.modules.ontology.timeseries.cache_completion import cache_completion_current

    if relationship_refresh and (force_rebuild or cache_repair_only):
        raise ValueError("A relationship refresh cannot also be a rebuild or a cache repair.")

    lock_mapping_admission(session, mapping.id)
    existing = session.exec(
        select(TabularOntologyMaterializationRun)
        .where(
            TabularOntologyMaterializationRun.mapping_id == mapping.id,
            col(TabularOntologyMaterializationRun.status).in_(ACTIVE_STATUSES),
        )
        .order_by(
            col(TabularOntologyMaterializationRun.created_at).desc(),
            col(TabularOntologyMaterializationRun.id).desc(),
        )
        .with_for_update(key_share=True)
        .limit(1)
    ).first()
    if existing is not None:
        if force_rebuild:
            require_active_rebuild(session, existing)
        if relationship_refresh and RELATIONSHIP_REFRESH_OPTION not in (
            existing.execution_options or {}
        ):
            raise ValueError(
                "A materialization of this mapping is already running; refresh its "
                "relationships after it finishes."
            )
        return existing
    # The run freezes the mapping's pin below; a pin left behind by a column
    # the table gained since approval would fail the run's source-schema check.
    refresh_compatible_schema_fingerprint(
        session, mapping=mapping, datatable=datatable, tenant_id=tenant_id
    )
    latest = session.exec(
        select(TabularOntologyMaterializationRun)
        .where(
            TabularOntologyMaterializationRun.mapping_id == mapping.id,
            not_superseded_attempt(),
        )
        .order_by(
            col(TabularOntologyMaterializationRun.created_at).desc(),
            col(TabularOntologyMaterializationRun.id).desc(),
        )
        .limit(1)
    ).first()
    require_automatic_refresh_allowed(
        latest, trigger_kind=trigger_kind, session=session, mapping=mapping
    )
    refresh_parent = (
        require_relationship_refresh_parent(
            latest=relationship_refresh_base(session, latest), mapping=mapping, datatable=datatable
        )
        if relationship_refresh
        else None
    )
    requested_options: dict[str, Any] = {
        "include_inferred_relationships": include_inferred_relationships
    }
    if force_rebuild:
        requested_options["force_rebuild"] = True
    dependency_fingerprint = relationship_dependency_fingerprint(session, mapping=mapping)
    if dependency_fingerprint:
        requested_options["relationship_dependency_fingerprint"] = dependency_fingerprint
    if trigger_kind != "manual":
        requested_options["trigger_kind"] = trigger_kind
    if materialization_context:
        requested_options["materialization_context"] = dict(materialization_context)
    if refresh_parent is not None:
        requested_options[RELATIONSHIP_REFRESH_OPTION] = {"parent_run_id": str(refresh_parent.id)}
    requested_options = stamp_relationship_semantics(requested_options, mapping)
    if cache_repair_only:
        repair_parent = cache_repair_baseline(session, latest, mapping=mapping, datatable=datatable)
        requested_options[CACHE_REPAIR_PARENT] = str(repair_parent.id)
    if (
        not force_rebuild
        and refresh_parent is None
        and latest is not None
        and (
            _run_matches_current_materialization_request(
                latest,
                mapping=mapping,
                datatable=datatable,
                requested_options=requested_options,
            )
            or (
                cache_repair_only and can_repair_cache(latest, mapping=mapping, datatable=datatable)
            )
        )
    ):
        from backend.modules.ontology.tabular_mapping.materialization.unchanged_input import (
            output_origin,
        )
        from backend.modules.ontology.tabular_mapping.property_index_recovery import (
            recover_completed_property_index,
        )

        output_parent = output_origin(session, cache_output_parent(session, latest))
        if not cache_repair_only and cache_completion_current(mapping, latest):
            recover_completed_property_index(session, parent=output_parent, actor_id=actor_id)
            return latest
        requested_options[CACHE_REPAIR_PARENT] = str(latest.id)
    now = utcnow()
    run = TabularOntologyMaterializationRun(
        tenant_id=tenant_id,
        project_id=mapping.project_id,
        project_branch_id=mapping.project_branch_id,
        datatable_id=datatable.id,
        mapping_id=mapping.id,
        source_transaction_id=datatable.live_transaction_id,
        schema_fingerprint=mapping.schema_fingerprint,
        status=STATUS_QUEUED,
        stage=STAGE_QUEUED,
        actor_id=actor_id,
        rows_total=int(datatable.row_count or 0),
        execution_options=requested_options,
        deadline_at=RUN_KIND.deadline_from(now),
        last_dispatched_at=now,
        dispatch_expires_at=now + RUN_KIND.dispatch_ttl,
        dispatch_count=1,
    )
    session.add(run)
    session.flush()
    session.info.setdefault(POST_COMMIT_MATERIALIZATION_DISPATCHES, set()).add(
        (run.id, run.project_branch_id)
    )
    return run


def claim_materialization_run(
    session: Session,
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID | None = None,
    take_turns: bool = True,
) -> ClaimResult:
    """Take the lease, or say why this worker may not have it.

    Current recovery dispatches without a token and the worker claims the run.
    ``lease_token`` only supports pre-upgrade messages still in flight during
    a rolling deploy; it must name the current legacy lease. A fresh claim is
    refused while another worker holds a live lease.

    Admission shares a fence with mapping purges. Materializations retain
    per-project concurrency and dependency checks in writer_admission. Before
    either, the run must hold the next fair turn across tenants (fair_queue);
    a legacy lease adoption is a run already executing and skips that check, and
    so does ``take_turns=False``, the quick lane: a turn held by a load waiting
    for the Job must not hold it, and tenant admission bounds each tenant there.
    """

    run = session.get(TabularOntologyMaterializationRun, run_id)
    if run is None:
        return Refused(run_id=run_id, reason="missing")
    if lease_token is None:
        # A run of a superseded or retired mapping must neither hold a fair
        # turn nor spend the slot.
        inactive = cancel_delivered_run_of_inactive_mapping(session, run)
        if inactive is not None:
            return inactive
        holder = fair_turn_holder(session, run) if take_turns else None
        if holder is not None:
            # Another tenant or project holds the next turn on the shared
            # worker. The actor re-offers this run once the refusal commits.
            logger.info("materialization run %s defers its turn to run %s", run_id, holder)
            return defer_for_fair_turn(session, run_id)

    blocker = materialization_admission_blocker(session, run)
    if blocker is not None:
        return refuse_claim(session, RUN_KIND, run_id, blocker)
    if lease_token is not None:
        return adopt_run(session, RUN_KIND, run_id, lease_token)

    result = claim_run(session, RUN_KIND, run_id)
    if isinstance(result, Claimed):
        forget_turn_decision()
        # A new attempt must not present the former worker's phase as live work.
        run.phase_progress = {}
        run.stage = "starting"
        run.active_stage_started_at = utcnow()
        run.active_stage_heartbeat_at = None
        session.add(run)
        session.flush()
        mapping = session.get(TabularOntologyMapping, run.mapping_id)
        if mapping is not None:
            with selected_branch_scope(run.project_branch_id):
                fingerprint = relationship_dependency_fingerprint(session, mapping=mapping)
            options = stamp_relationship_semantics(run.execution_options, mapping)
            if fingerprint:
                options["relationship_dependency_fingerprint"] = fingerprint
            else:
                options.pop("relationship_dependency_fingerprint", None)
            if options != run.execution_options:
                if output_inputs_changed(run.execution_options, options):
                    # A committed prefix may contain relationships to the former
                    # target generation. Replay it before certifying fresh output.
                    cursor = session.get(TabularMaterializationRunCursor, run.id)
                    if cursor is not None:
                        cursor.stream_fingerprint = ""
                        session.add(cursor)
                run.execution_options = options
                session.add(run)
                session.flush()
    return result


@contextmanager
def materialization_lease(
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    session_factory: Callable[[], Any] | None = None,
    interval: float | None = None,
) -> Iterator[RunLeaseHandle]:
    """Renew this run's lease on a timer for the duration of the work.

    ``session_factory`` and ``interval`` default to the heartbeat's own small
    engine and the kind's declared interval; they are injectable because a
    test has to watch several beats land without waiting a minute for each.

    On a timer, not on progress callbacks: a worker alive inside one long
    statement has no callback to make, and starving its own lease is what let
    recovery put a second worker on a run that was working perfectly well.

    The beat also survives cancellation. Killing it on cancel is what produced
    "the row reads cancelled and the worker is still committing writes": the
    lease expired under a live worker, so the sweep terminalized the row and
    the mapping's active-set slot freed up for a concurrent run.
    """

    with run_lease(
        RUN_KIND,
        run_id,
        lease_token=lease_token,
        session_factory=session_factory,
        interval=interval,
    ) as handle:
        yield handle


def complete_materialization_run(
    session: Session,
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    status: str,
    values: dict[str, Any] | None = None,
) -> None:
    """Record a successful terminal status, fenced against a superseded lease."""

    complete_run(
        session,
        RUN_KIND,
        run_id,
        lease_token=lease_token,
        status=status,
        values=values,
    )


def fail_run(
    session_factory: Callable[[], Any],
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    message: str,
    failure_kind: str = "error",
    stage_timings: dict[str, object] | None = None,
    deterministic_failure: str | None = None,
) -> None:
    """Mark a run failed so the UI stops showing it as in-flight.

    Fenced: this used to write by primary key with no predicate at all, so a
    zombie worker could stamp ``failed`` over a run another worker owned and
    was halfway through.

    ``deterministic_failure`` names the configuration class that ended the run
    (see ``materialization_deterministic_failure``); automatic refresh holds on it.
    """
    try:
        with session_factory() as side:
            from backend.modules.ontology.tabular_mapping.materialization.committed_counts import (
                COMMITTED_COUNTS_OPTION,
                failed_run_counts,
            )

            # The work transaction is gone; what its checkpoints committed
            # is still on the ledger, so report it instead of the default 0.
            counted = failed_run_counts(side, run_id)
            values: dict[str, Any] = {"stage": STATUS_FAILED, **counted.values}
            failure_options: dict[str, Any] = {COMMITTED_COUNTS_OPTION: counted.option}
            if stage_timings is not None:
                failure_options["stage_timings"] = stage_timings
            if deterministic_failure is not None:
                failure_options[DETERMINISTIC_FAILURE_OPTION] = deterministic_failure_option(
                    deterministic_failure
                )
            if failure_options:
                # The merge participates in the same token-fenced UPDATE as the
                # failure; it cannot overwrite another attempt or other options.
                values["execution_options"] = text(
                    "coalesce(execution_options, '{}'::jsonb) || CAST(:failure_options AS jsonb)"
                ).bindparams(failure_options=json.dumps(failure_options))
            fail_run_fenced(
                side,
                RUN_KIND,
                run_id,
                lease_token=lease_token,
                error=message,
                failure_kind=failure_kind,
                values=values,
            )
            from backend.modules.ontology.projection.materialization_projection_terminal import (
                close_terminal_materialization_projection,
            )

            close_terminal_materialization_projection(side, run_id=run_id)
            side.commit()
    except RunLeaseLost:
        logger.warning("materialization %s: not recording failure, the lease moved on", run_id)
    except Exception:  # noqa: BLE001
        logger.exception("materialization %s: could not record failure", run_id)


__all__ = [
    "ACTIVE_STATUSES",
    "BLOCKED_PROJECT_ADMISSION",
    "POST_COMMIT_MATERIALIZATION_DISPATCHES",
    "RUN_KIND",
    "STAGE_QUEUED",
    "STAGE_READING_ROWS",
    "STATUS_CANCELLED",
    "STATUS_FAILED",
    "STATUS_QUEUED",
    "STATUS_RUNNING",
    "STATUS_STALLED",
    "MaterializationCancelled",
    "MaterializationProgress",
    "cancel_run",
    "check_cancellation",
    "claim_materialization_run",
    "complete_materialization_run",
    "enqueue_materialization_run",
    "fail_run",
    "materialization_lease",
    "materialization_run_health",
    "record_progress",
    "request_run_cancellation",
    "run_is_stalled",
]
