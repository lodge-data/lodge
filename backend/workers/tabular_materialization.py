"""Dramatiq actor for queued tabular materialization runs.

The API writes a ``queued`` run row and returns it immediately; this actor
executes the projection in the worker process. Materializing a large table
runs for minutes, which is why it cannot live inside the HTTP request: the
proxy cuts the connection first, the operator watches a spinner on a dead
request, and navigating away abandons the work.

The actor is the shared lifecycle's four-step shape: claim, commit, work under
a timer-renewed lease, terminalize fenced. Every write to the run row goes
through ``backend.core.runtime``, so a
second worker cannot be put on a live materialization and a zombie cannot
stamp ``completed`` over a run somebody else owns.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING

from backend.workers.tabular_materialization_actor import (
    run_quick_materialization_actor,
    run_tabular_materialization_actor,
)

if TYPE_CHECKING:  # imported lazily at runtime to keep actor import cheap
    from sqlmodel import Session

    from backend.core.runtime import RunLeaseHandle
    from backend.modules.ontology.tabular_mapping.materialization.progress import StageTimings

logger = logging.getLogger(__name__)


def _set_materialization_application_name(session: Session, run_id: uuid.UUID, stage: str) -> None:
    """Tag the current transaction for exact pg_stat_activity joins."""

    from sqlalchemy import text

    # PostgreSQL accepts at most 63 bytes.  The UUID is before the stage so
    # it remains intact when a long stage name is shortened.
    session.execute(
        text("SELECT set_config('application_name', :name, true)"),
        {"name": f"materialization:{run_id}:{stage}"[:63]},
    )


def execute_materialization_run(
    *,
    run_id: uuid.UUID,
    lease: RunLeaseHandle,
    lease_token: uuid.UUID,
    include_inferred_relationships: bool | None = None,
    stage_timings_sec: StageTimings | None = None,
) -> None:
    """Keep materialization events deferred through terminal commit.

    The projector has its own nested deferral window, but the terminal domain
    event is persisted before this worker's fenced status commit. An outer
    window prevents a crash in that gap from notifying consumers about an
    event whose transaction later rolls back.
    """
    from backend.modules.events.bus import deferred_dispatch
    from backend.modules.ontology.tabular_mapping.materialization.input_writes import (
        MaterializationInputContended,
    )
    from backend.modules.ontology.tabular_mapping.materialization.resource_budget import (
        MaterializationMemoryCapacityError,
    )

    try:
        with deferred_dispatch():
            _execute_materialization_run(
                run_id=run_id,
                lease=lease,
                lease_token=lease_token,
                include_inferred_relationships=include_inferred_relationships,
                stage_timings_sec=stage_timings_sec,
            )
    except MaterializationInputContended:
        from backend.workers.materialization_input_retry import (
            record_materialization_input_contention,
        )

        record_materialization_input_contention(run_id=run_id, lease_token=lease_token)
    except MaterializationMemoryCapacityError as exc:
        from backend.workers.materialization_input_retry import wait_for_worker_memory

        if not wait_for_worker_memory(exc, run_id=run_id, lease_token=lease_token):
            raise


def _execute_materialization_run(
    *,
    run_id: uuid.UUID,
    lease: RunLeaseHandle,
    lease_token: uuid.UUID,
    include_inferred_relationships: bool | None = None,
    stage_timings_sec: StageTimings | None = None,
) -> None:
    """Project one claimed run, then terminalize it fenced.

    Split out of the actor so the lifecycle around it -- claim, lease,
    terminalization -- reads as one shape and can be tested without a broker.
    """

    from sqlmodel import col, select

    import backend.workers.runtime as runtime
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.core.ops.drain_lease import hold_drain_lease
    from backend.core.runtime import (
        RunLeaseLost,
        apply_run_timeouts,
        complete_run,
        lock_run_for_commit,
    )
    from backend.core.runtime import fail_run as fail_run_fenced
    from backend.core.runtime.sessions import progress_session
    from backend.models.tables.data_tables import DataTable
    from backend.models.tables.tabular_ontology import (
        TabularOntologyMapping,
        TabularOntologyMaterializationRun,
    )
    from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
    from backend.modules.ontology.identity_resolution.runs.automatic_run_promotion import (
        promote_after_materialization,
    )
    from backend.modules.ontology.identity_resolution.runs.automatic_runs import (
        mapping_resolution_entity_type,
    )
    from backend.modules.ontology.projection.async_runs import (
        RUN_KIND,
        STATUS_FAILED,
        MaterializationProgress,
        fail_run,
    )
    from backend.modules.ontology.projection.runner import run_tabular_mapping_projection
    from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
        MaterializationTerminalState,
    )
    from backend.modules.ontology.tabular_mapping.materialization.unchanged_input import (
        kept_unchanged_load,
    )
    from backend.workers.materialization_side_write import (
        commit_materialization_side_write,
    )

    progress = MaterializationProgress(progress_session, run_id=run_id, lease_token=lease_token)
    work_session: Session | None = None
    tagged_stage: str | None = None

    def report(
        stage: str,
        rows_processed: int | None = None,
        rows_total: int | None = None,
    ) -> None:
        nonlocal tagged_stage
        # Every progress checkpoint is also a lifecycle checkpoint: a lost
        # lease or a passed deadline unwinds here, cooperatively, before the
        # sweep has to terminalize a worker that cannot be reasoned with.
        lease.check()
        if work_session is not None and stage != tagged_stage:
            # Tag each transaction immediately before its work.  The phase
            # fence resets the tag with the transaction, so the next report
            # establishes the next exact statement attribution.
            _set_materialization_application_name(work_session, run_id, stage)
            tagged_stage = stage
        progress.report(stage, rows_processed, rows_total)

    with runtime.get_session() as session:
        work_session = session
        # A materialization writes the graph. An unbounded statement holding
        # those locks is what froze every other writer, so both ceilings are
        # set for the whole work transaction.
        apply_run_timeouts(session, RUN_KIND)

        run = session.get(TabularOntologyMaterializationRun, run_id)
        if run is None:
            logger.warning("materialization run %s vanished before execution", run_id)
            return
        options = dict(run.execution_options or {})
        resolved_include_inferred_relationships = (
            bool(options.get("include_inferred_relationships"))
            if include_inferred_relationships is None
            else include_inferred_relationships
        )
        resolved_trigger_kind = str(options.get("trigger_kind") or "manual")
        raw_materialization_context = options.get("materialization_context")
        resolved_materialization_context = (
            dict(raw_materialization_context)
            if isinstance(raw_materialization_context, dict)
            else None
        )

        mapping = session.get(TabularOntologyMapping, run.mapping_id)
        datatable = session.get(DataTable, run.datatable_id)
        if mapping is None or datatable is None:
            fail_run(
                runtime.get_session,
                run_id=run_id,
                lease_token=lease_token,
                message="mapping or source table no longer exists",
            )
            return

        terminal_state = MaterializationTerminalState()
        runtime_plan = _log_pool_headroom_plan(session, run_id=run_id)
        run.execution_options = {
            **(run.execution_options or {}),
            "runtime_plan": runtime_plan,
        }
        session.add(run)

        def phase_checkpoint() -> None:
            """Fenced mid-run commit: cap the vacuum-horizon pin.

            A 35k-row materialization held ONE transaction for 30-56
            minutes in production. That transaction pinned the
            database-wide vacuum horizon, dead index entries accumulated
            on every churned table, and reads degraded until they
            saturated the VM's disk-bandwidth cap (the Aug 24 freezes).
            Committing at the projector's phase boundaries bounds the pin
            to the longest single phase.

            The fence is the SAME one the terminal commit uses: the run
            row is locked with the token predicate through this COMMIT,
            so a revoked or superseded lease raises here and rolls back
            only the current phase — a zombie still cannot persist
            anything after losing its lease. Expiry is suppressed for the
            commit because the projector keeps working with its in-memory
            ORM rows; nothing else writes them mid-run (the lease is what
            guarantees that). The deferred event batch is flushed
            immediately AFTER the commit: those events' rows are durable,
            so announcing them cannot describe rolled-back work — while
            holding them would drop them permanently if a later phase
            failed, because the rerun's upsert path does not re-emit for
            rows that already exist. SET LOCAL timeouts die with the
            transaction, so they are re-applied (apply_run_timeouts
            documents exactly this pattern).
            """
            nonlocal tagged_stage

            from backend.modules.events.bus import flush_deferred_dispatch

            lease.check()
            lock_run_for_commit(session, RUN_KIND, run_id, lease_token)
            prior_expire = session.expire_on_commit
            session.expire_on_commit = False
            try:
                session.commit()
            finally:
                session.expire_on_commit = prior_expire
            flush_deferred_dispatch()
            apply_run_timeouts(session, RUN_KIND)
            # The transaction-local application tag is gone after COMMIT;
            # expose the checkpoint itself until the next stage announces a
            # more specific operation.
            _set_materialization_application_name(session, run_id, "phase_checkpoint")
            tagged_stage = None

        def fenced_side_write(operation: Callable[[Session], None]) -> None:
            """Commit one idempotent side ledger through this run's lease.

            The operation receives a fresh session so PostgreSQL can execute it
            concurrently with the main row transaction. The run-token row lock
            is acquired in that SAME transaction immediately before commit;
            losing ownership therefore rolls the side write back exactly like
            the primary phase checkpoint.
            """

            commit_materialization_side_write(
                get_session=runtime.get_session,
                tenant_id=run.tenant_id,
                run_kind=RUN_KIND,
                run_id=run_id,
                lease_token=lease_token,
                check_lease=lease.check,
                operation=operation,
                source_session=session,
            )

        # Persist the runtime plan before projection queries can autoflush its
        # run-row UPDATE and retain that lock throughout source preparation.
        # Heartbeat and progress use independent transactions on the same row.
        phase_checkpoint()

        # Workers have no authenticated request middleware to install the
        # tenant context. Object storage fails closed without it, so the run's
        # persisted tenant is the scope for every source read and output write.
        with tenant_scope(run.tenant_id):
            # Deploys wait for this rather than SIGKILLing it mid-write.
            with hold_drain_lease("materialize", label=f"mapping={mapping.id}"):
                executed = run_tabular_mapping_projection(
                    session,
                    mapping=mapping,
                    datatable=datatable,
                    tenant_id=run.tenant_id,
                    actor_id=run.actor_id,
                    trigger_kind=resolved_trigger_kind,
                    allow_stale_schema=False,
                    include_inferred_relationships=resolved_include_inferred_relationships,
                    materialization_context=resolved_materialization_context,
                    existing_run=run,
                    progress_callback=report,
                    deferred_terminal_state=terminal_state,
                    phase_checkpoint=phase_checkpoint,
                    fenced_side_write=fenced_side_write,
                    stage_timings_sec=stage_timings_sec,
                )

        # The in-memory signal is an early abort, not the commit fence.  A
        # reclaim can commit in the gap between check() and commit().
        lease.check()
        if executed.lease_token != lease_token:
            raise RunLeaseLost(f"materialization run {run_id} lease was superseded")
        status, error = terminal_state.require()
        # PostgreSQL row-locks the token predicate through COMMIT.  Revocation
        # either won already (and this raises, rolling back every graph/output
        # write) or waits until this transaction commits and is ordered after
        # it.  The terminal transition commits atomically with the outputs.
        lease.prepare_terminalization()
        lock_run_for_commit(session, RUN_KIND, run_id, lease_token)
        # A run that kept an earlier load's results wrote nothing: no index,
        # graph refresh or entity resolution follows it.
        wrote_outputs = status != STATUS_FAILED and not kept_unchanged_load(executed)
        if wrote_outputs:
            from backend.modules.ontology.tabular_mapping.graph_refresh_dependency import (
                defer_or_enqueue_graph_refresh,
            )
            from backend.modules.ontology.tabular_mapping.property_index_runs import (
                schedule_property_index_run,
            )

            pending_index = (executed.execution_options or {}).get("property_index_work_pending")
            if pending_index is not None:
                schedule_property_index_run(
                    session,
                    materialization_run=executed,
                    rows_total=pending_index["rows_total"],
                    scratch_generation=(
                        uuid.UUID(pending_index["generation"])
                        if pending_index["generation"]
                        else None
                    ),
                )
                executed.execution_options = {
                    key: value
                    for key, value in executed.execution_options.items()
                    if key != "property_index_work_pending"
                }
            defer_or_enqueue_graph_refresh(session, executed)
        if status != STATUS_FAILED:
            executed.rows_processed = executed.row_count
            executed.rows_total = executed.row_count
        session.add(executed)
        resolution_tenant_id = executed.tenant_id
        resolution_project_id = executed.project_id
        resolution_entity_type = mapping_resolution_entity_type(mapping.mapping_config)
        terminal_values = {"stage": status}
        if status == STATUS_FAILED:
            fail_run_fenced(
                session,
                RUN_KIND,
                run_id,
                lease_token=lease_token,
                error=error or "materialization failed",
                values=terminal_values,
            )
        else:
            complete_run(
                session,
                RUN_KIND,
                run_id,
                lease_token=lease_token,
                status=status,
                values={**terminal_values, "error": None},
            )
        session.commit()
        row_count = executed.row_count
        entity_count = executed.entity_count
        property_index_run_id = session.exec(
            select(TabularOntologyPropertyIndexRun.id).where(
                TabularOntologyPropertyIndexRun.materialization_run_id == run_id,
                col(TabularOntologyPropertyIndexRun.is_current).is_(True),
            )
        ).first()
        property_index_branch_id = executed.project_branch_id

    if property_index_run_id is not None and status != STATUS_FAILED:
        from backend.modules.ontology.tabular_mapping.property_index_runs import (
            dispatch_property_index_run,
        )

        try:
            dispatch_property_index_run(
                run_id=property_index_run_id,
                project_branch_id=property_index_branch_id,
            )
        except Exception:
            # The queued database row is authoritative and the shared sweep
            # re-offers it after dispatch_expires_at. The graph transaction is
            # already terminal and must not be rewritten as failed merely
            # because this best-effort broker offer was unavailable.
            logger.exception(
                "property index run %s broker offer failed; recovery will re-dispatch",
                property_index_run_id,
            )

    if wrote_outputs:
        # The resolution request committed with the entities; start it now
        # rather than on the recovery sweep's next tick.
        promote_after_materialization(
            runtime.get_session,
            tenant_id=resolution_tenant_id,
            project_id=resolution_project_id,
            project_branch_id=property_index_branch_id,
            entity_type_name=resolution_entity_type,
        )

    if status == STATUS_FAILED and resolved_trigger_kind == "scheduled":
        _enqueue_repaired_scheduled_retry(run_id)

    logger.info(
        "materialization run %s completed status=%s rows=%s entities=%s",
        run_id,
        status,
        row_count,
        entity_count,
    )


def _enqueue_repaired_scheduled_retry(failed_run_id: uuid.UUID) -> None:
    """Turn an automatic repair into a new durable run, never inline work."""

    import backend.workers.runtime as runtime
    from backend.modules.ontology.tabular_mapping.materialization.automatic_repair import (
        enqueue_repaired_materialization_retry,
    )

    try:
        with runtime.get_session() as session:
            successor = enqueue_repaired_materialization_retry(
                session,
                failed_run_id=failed_run_id,
            )
            if successor is None:
                # Keeps the reason a repair stopped (``automatic_repair``).
                session.commit()
                return
            successor_id = str(successor.id)
            session.commit()
        enqueue_tabular_materialization_run(successor_id)
    except Exception:
        logger.exception(
            "scheduled materialization %s automatic repair retry failed to enqueue",
            failed_run_id,
        )


def _log_pool_headroom_plan(session: Session, *, run_id: uuid.UUID) -> dict[str, int]:
    """Record once per run how far this run may fan out beyond its session.

    The value insert shards and the bundle side write re-check the pool at
    each batch; this is the run-level answer an operator reads when a
    container's pool is too small to lend any connection.
    """

    from backend.config import settings
    from backend.core.clients.pool_headroom import per_thread_pool_headroom
    from backend.modules.ontology.property_values.bulk_writes import value_insert_shard_count
    from backend.modules.ontology.tabular_mapping.materialization.inserts import (
        bundle_side_write_fits_pool,
    )

    plan = {
        "pool_spare_connections": per_thread_pool_headroom(session),
        "value_insert_requested_shards": int(settings.materialization_value_insert_workers),
        "value_insert_selected_shards": value_insert_shard_count(
            session, requested=int(settings.materialization_value_insert_workers)
        ),
        "bundle_side_write_threaded": int(bundle_side_write_fits_pool(session)),
    }
    logger.info(
        "materialization run %s pool headroom: per_thread_spare=%d value_insert_shards=%d "
        "bundle_side_write=%s",
        run_id,
        plan["pool_spare_connections"],
        plan["value_insert_selected_shards"],
        "threaded" if plan["bundle_side_write_threaded"] else "inline",
    )
    return plan


def enqueue_tabular_materialization_run(run_id: str) -> None:
    """Offer scheduled/agent work through the same owner-aware dispatcher."""

    from backend.core.ontology.branch_scope import current_project_branch_id
    from backend.modules.ontology.projection.materialization_run_kind import (
        dispatch_materialization_run,
    )

    dispatch_materialization_run(
        run_id=uuid.UUID(run_id), project_branch_id=current_project_branch_id()
    )


__all__ = [
    "enqueue_tabular_materialization_run",
    "execute_materialization_run",
    "run_quick_materialization_actor",
    "run_tabular_materialization_actor",
]
