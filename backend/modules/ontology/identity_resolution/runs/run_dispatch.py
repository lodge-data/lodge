"""Queued, worker-executed entity-resolution runs."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_COMPLETED,
    RESOLUTION_RUN_QUEUED,
    RESOLUTION_RUN_RUNNING,
    EntityGraphRevision,
    EntityResolutionRun,
)
from backend.models.knowledge.identity_resolution_constants import CROSS_PROJECT_RUN_JOB_KIND
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.ontology.cross_project_resolution.execution import (
    execute_cross_project_run,
)
from backend.modules.ontology.identity_resolution.candidates.accepted_candidates import (
    unapplied_accepted_merge_count,
)
from backend.modules.ontology.identity_resolution.durable_checkpoints import (
    ResolutionCheckpointStore,
)
from backend.modules.ontology.identity_resolution.runs.cycle_child_lifecycle import (
    interrupt_active_cycle_children,
)
from backend.modules.ontology.identity_resolution.runs.execution_fence import (
    assert_checkpoint_lease_or_rollback,
)
from backend.modules.ontology.identity_resolution.runs.progress import (
    ResolutionRunProgress,
    SessionFactory,
)
from backend.modules.ontology.identity_resolution.runs.repair_dispatch import (
    execute_queued_branch_resolution_rebase,
    execute_queued_decision_batch_adjudication,
    execute_queued_decision_batch_repair,
    execute_queued_decision_batch_restore,
    execute_queued_decision_repair,
    execute_queued_decision_restore,
)
from backend.modules.ontology.identity_resolution.runs.reset import (
    reset_project_resolution_state,
)
from backend.modules.ontology.identity_resolution.runs.run_events import (
    publish_resolution_run_terminal_event,
)
from backend.modules.ontology.identity_resolution.runs.run_failures import (
    persist_cancelled_resolution_run,
    persist_failed_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.run_leases import (
    ResolutionRunLeaseLost,
    assert_resolution_run_lease,
)
from backend.modules.ontology.identity_resolution.runs.run_maintenance import (
    record_committed_identity_resolution_run_table_maintenance,
)
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    REQUESTED_METADATA_KEY,
)
from backend.modules.ontology.identity_resolution.runs.runs import run_contract_resolution
from backend.modules.ontology.identity_resolution.types import (
    ResolutionRunCancelled,
    ResolutionRunResult,
)
from backend.modules.ontology.resolution.helpers import (
    supersede_open_decisions_from_older_contracts,
)
from backend.modules.ontology.resolution.unrefreshed_proposals import (
    supersede_after_converged_cycle,
)

logger = logging.getLogger(__name__)

#: Queued jobs that reuse the run row for decision maintenance, by ``job_kind``.
_REPAIR_JOBS = {
    "decision_repair": execute_queued_decision_repair,
    "decision_repair_batch": execute_queued_decision_batch_repair,
    "decision_restore": execute_queued_decision_restore,
    "decision_restore_batch": execute_queued_decision_batch_restore,
    "decision_adjudication_batch": execute_queued_decision_batch_adjudication,
    "branch_resolution_rebase": execute_queued_branch_resolution_rebase,
}


def _durable_session_factory(
    session: Session,
    progress_session_factory: SessionFactory | None,
) -> SessionFactory | None:
    """A factory for checkpoint writes, independent of progress reporting.

    Durability and progress are different concerns, but the checkpoint store
    used to be built only when a progress reporter supplied a session factory.
    The worker supplies one; nothing else does, so every headless run -- CLI,
    script, backfill -- silently wrote no checkpoints at all and a crash threw
    away the whole pass. On the archive corpus that cost a 5h34m Codex
    adjudication pass that had been checkpointing into the void.

    Any second session on the caller's own engine is enough: a checkpoint has
    to commit on its own, outside the run's long transaction, and that is the
    only thing being asked of it here.
    """

    if progress_session_factory is not None:
        return progress_session_factory
    bind = session.get_bind()
    if bind is None:
        return None

    @contextmanager
    def _factory() -> Iterator[Session]:
        with Session(bind) as durable:
            yield durable

    return _factory


def execute_queued_resolution_run(
    session: Session,
    *,
    run_id: uuid.UUID,
    progress_session_factory: SessionFactory | None = None,
    lease_token: uuid.UUID | None = None,
) -> ResolutionRunResult | None:
    """Execute one queued run to completion with committed-run semantics.

    Loads the queued row, replays the enqueue-time request parameters, runs the
    canonical pipeline against it (which commits the running transition up
    front and persists a failed status on any error), then commits and runs the
    post-commit table maintenance -- the same guarantees as
    ``run_committed_contract_resolution``. Returns ``None`` when the run is
    missing or no longer queued (a duplicate delivery, or a run cancelled while
    still queued), which is logged rather than raised so a redelivered message
    cannot re-execute a finished run. A cooperative cancel mid-run also returns
    ``None`` after the run has been persisted as cancelled.
    """

    # FOR UPDATE closes the cancel race: the guard read and the queued->running
    # flip serialize against the cancel endpoint's locked read, so a cancel
    # either lands before (worker drops the run) or after (the cooperative
    # checks observe it) -- never in between.
    run = session.get(EntityResolutionRun, run_id, with_for_update=True)
    if run is None:
        logger.warning("entity resolution run %s not found; dropping message", run_id)
        return None
    valid_status = run.status == RESOLUTION_RUN_QUEUED or (
        lease_token is not None and run.status == RESOLUTION_RUN_RUNNING
    )
    if not valid_status:
        logger.warning(
            "entity resolution run %s is %s, not queued; dropping duplicate execution",
            run_id,
            run.status,
        )
        session.rollback()
        return None
    if lease_token is not None:
        assert_resolution_run_lease(
            session,
            run_id=run.id,
            lease_token=lease_token,
        )
    requested = dict((run.metadata_json or {}).get(REQUESTED_METADATA_KEY) or {})
    apply_auto_merge = bool(requested.get("apply_auto_merge", True))
    run_to_convergence = bool(requested.get("run_to_convergence", False))
    progress = (
        ResolutionRunProgress(
            run_id=run.id,
            session_factory=progress_session_factory,
            lease_token=lease_token,
        )
        if progress_session_factory is not None
        else None
    )
    repair_job = _REPAIR_JOBS.get(str(requested.get("job_kind")))
    if repair_job is not None:
        repair_job(session, run=run, requested=requested, progress=progress)
        return None
    durable_session_factory = _durable_session_factory(session, progress_session_factory)
    checkpoint_store = (
        ResolutionCheckpointStore(
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            run_id=run.id,
            session_factory=durable_session_factory,
            storage=get_object_storage(),
            lease_token=lease_token,
        )
        if durable_session_factory is not None
        else None
    )
    if checkpoint_store is None:
        logger.warning(
            "resolution run %s has no durable session: adjudication checkpoints "
            "are disabled and an interrupted pass will be lost entirely",
            run.id,
        )
    if requested.get("job_kind") == CROSS_PROJECT_RUN_JOB_KIND:
        execute_cross_project_run(
            session,
            run=run,
            requested=requested,
            progress=progress,
            checkpoint_store=checkpoint_store,
        )
        return None
    if run_to_convergence:
        return _execute_resolution_cycle(
            session,
            run=run,
            progress=progress,
            apply_auto_merge=apply_auto_merge,
            checkpoint_store=checkpoint_store,
            durable_session_factory=durable_session_factory,
        )
    try:
        result = run_contract_resolution(
            session,
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            contract_id=run.contract_id,
            actor_id=run.created_by,
            apply_auto_merge=apply_auto_merge,
            run=run,
            progress=progress,
            checkpoint_store=checkpoint_store,
            durable_session_factory=durable_session_factory,
        )
    except ResolutionRunCancelled:
        # The pipeline already rolled back and persisted the cancelled status.
        if progress is not None:
            progress.cancelled()
        logger.info("entity resolution run %s cancelled by operator", run_id)
        return None
    if checkpoint_store is not None:
        checkpoint_store.assert_lease()
    session.commit()
    record_committed_identity_resolution_run_table_maintenance(session, run=result.run)
    if progress is not None:
        # Terminal write after the commit: the completed status and the final
        # progress payload are both visible to the polling UI.
        progress.finish()
    return result


def _execute_resolution_cycle(
    session: Session,
    *,
    run: EntityResolutionRun,
    progress: ResolutionRunProgress | None,
    apply_auto_merge: bool,
    checkpoint_store: ResolutionCheckpointStore | None,
    durable_session_factory: SessionFactory | None,
) -> ResolutionRunResult | None:
    """Execute a durable multi-pass cycle under the API-created root run."""

    from backend.modules.ontology.identity_resolution.fixpoint import (
        next_pass_requires_sql_blocking,
        resolve_to_fixpoint,
    )
    from backend.modules.ontology.identity_resolution.runs.fixpoint_frontier import (
        resolution_run_frontier_entity_ids,
    )

    requested = dict((run.metadata_json or {}).get(REQUESTED_METADATA_KEY) or {})
    prior_cycle = dict((run.metadata_json or {}).get("resolution_cycle") or {})
    prior_passes = list(prior_cycle.get("passes") or [])
    initial_frontier_entity_ids = None
    initial_include_sql_blocking = True
    if prior_passes and prior_passes[-1].get("run_id"):
        initial_frontier_entity_ids = resolution_run_frontier_entity_ids(
            session,
            run_id=uuid.UUID(str(prior_passes[-1]["run_id"])),
        )
        prior_pass = prior_passes[-1]
        sql_blocking_truncated = bool(
            prior_pass.get(
                "sql_blocking_truncated",
                prior_pass.get("candidate_pairs_truncated", False),
            )
        )
        initial_include_sql_blocking = next_pass_requires_sql_blocking(
            applied_auto_merges=int(prior_pass.get("applied_auto_merges") or 0),
            sql_blocking_truncated=sql_blocking_truncated,
        )
    run.status = RESOLUTION_RUN_RUNNING
    run.started_at = utcnow()
    run.metadata_json = {
        **dict(run.metadata_json or {}),
        "resolution_cycle": {**prior_cycle, "state": "running", "passes": prior_passes},
    }
    session.add(run)
    session.commit()
    try:
        if requested.get("restart_project_from_source") and not prior_cycle.get(
            "project_reset_completed"
        ):
            if progress is not None:
                progress.stage("preflight")
                progress.checkpoint()
            reset_counts = reset_project_resolution_state(
                session,
                tenant_id=run.tenant_id,
                project_id=run.project_id,
                actor_id=run.created_by,
                preserve_run_id=run.id,
                checkpoint=progress.checkpoint if progress is not None else None,
                discard_human_decisions=requested.get("discard_human_decisions"),
            )
            root = session.get(EntityResolutionRun, run.id)
            if root is None:
                raise RuntimeError(f"resolution cycle root {run.id} disappeared during reset")
            root.metadata_json = {
                **dict(root.metadata_json or {}),
                "resolution_cycle": {
                    **dict((root.metadata_json or {}).get("resolution_cycle") or {}),
                    "project_reset_completed": True,
                    "project_reset_counts": reset_counts,
                    "passes": [],
                },
            }
            session.add(root)
            if checkpoint_store is not None:
                checkpoint_store.assert_lease()
            session.commit()
            prior_passes = []
            initial_frontier_entity_ids = None
            initial_include_sql_blocking = True
            if progress is not None:
                progress.checkpoint()
        cycle = resolve_to_fixpoint(
            session,
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            contract_id=run.contract_id,
            actor_id=run.created_by,
            apply_auto_merge=apply_auto_merge,
            progress=progress,
            cycle_run_id=run.id,
            commit_each_pass=True,
            checkpoint_store=checkpoint_store,
            durable_session_factory=durable_session_factory,
            pass_number_offset=len(prior_passes),
            initial_reservoir_multiplier=int(prior_cycle.get("next_reservoir_multiplier") or 1),
            initial_embedding_frontier_entity_ids=initial_frontier_entity_ids,
            initial_include_sql_blocking=initial_include_sql_blocking,
        )
        root = session.get(EntityResolutionRun, run.id)
        if root is None:
            raise RuntimeError(f"resolution cycle root {run.id} disappeared")
        resumed_pass_payloads = [asdict(item) for item in cycle.passes]
        for payload in resumed_pass_payloads:
            for key in ("revision_id", "run_id"):
                if payload[key] is not None:
                    payload[key] = str(payload[key])
        pass_payloads = [*prior_passes, *resumed_pass_payloads]
        last = cycle.passes[-1] if cycle.passes else None
        last_payload = pass_payloads[-1] if pass_payloads else {}
        activation_gate_blocked = any(
            bool(item.get("activation_gate_blocked")) for item in pass_payloads
        )
        candidate_pairs_truncated = any(
            bool(item.get("candidate_pairs_truncated")) for item in pass_payloads
        )
        candidate_frontier_exhausted = cycle.frontier_exhausted
        if candidate_frontier_exhausted and not activation_gate_blocked:
            supersede_open_decisions_from_older_contracts(session, run=root)
        # A cycle whose embedding lane keeps surfacing fresh candidates never
        # exhausts its frontier, so the cleanup above never fires and proposals
        # earlier runs left stay in review. A converged cycle that searched
        # every entity can still vouch for the queue.
        supersede_after_converged_cycle(
            session, root=root, converged=cycle.converged, passes=pass_payloads
        )
        proposed_remaining = _proposed_decision_count(session, run=root)
        unapplied_accepted_merges = unapplied_accepted_merge_count(session, run=root)
        cycle_complete = (
            candidate_frontier_exhausted
            and not candidate_pairs_truncated
            and not activation_gate_blocked
            and int(last_payload.get("review") or 0) == 0
            and proposed_remaining == 0
            and unapplied_accepted_merges == 0
        )
        root.status = RESOLUTION_RUN_COMPLETED
        root.completed_at = utcnow()
        root.counts = {
            "pass_count": len(pass_payloads),
            "auto_merge": sum(int(item.get("auto_merges") or 0) for item in pass_payloads),
            "applied_auto_merge": sum(
                int(item.get("applied_auto_merges") or 0) for item in pass_payloads
            ),
            "accepted_merge_reconciliations": sum(
                int(item.get("accepted_merge_reconciliations") or 0) for item in pass_payloads
            ),
            "review_total": sum(int(item.get("review") or 0) for item in pass_payloads),
            "cannot_link": sum(int(item.get("cannot_link") or 0) for item in pass_payloads),
            "specialization": sum(int(item.get("specialization") or 0) for item in pass_payloads),
            "fresh_candidates_remaining": int(last_payload.get("fresh_candidates") or 0),
            "candidate_pairs_truncated": candidate_pairs_truncated,
            "saturated_entities": int(last_payload.get("saturated_entities") or 0),
            "embedding_ann_blind_entities": int(last_payload.get("blind_entities") or 0),
            "candidate_frontier_exhausted": candidate_frontier_exhausted,
            "proposed_decisions_remaining": proposed_remaining,
            "unapplied_accepted_merges": unapplied_accepted_merges,
            "resolution_complete": cycle_complete,
            "activation_gate_blocked": activation_gate_blocked,
        }
        root.metadata_json = {
            **dict(root.metadata_json or {}),
            "resolution_cycle": {
                **{
                    key: value
                    for key, value in dict(
                        (root.metadata_json or {}).get("resolution_cycle") or {}
                    ).items()
                    if key.startswith("project_reset_")
                },
                "state": "complete" if cycle_complete else "incomplete",
                "converged": cycle.converged,
                "complete": cycle_complete,
                "unapplied_accepted_merges": unapplied_accepted_merges,
                "passes": pass_payloads,
            },
        }
        session.add(root)
        interrupt_active_cycle_children(
            session,
            root_run=root,
            reason="root_completed",
        )
        publish_resolution_run_terminal_event(session, run=root)
        if checkpoint_store is not None:
            checkpoint_store.assert_lease()
        session.commit()
        if progress is not None:
            progress.finish()
        revision_id = last.revision_id if last is not None else last_payload.get("revision_id")
        revision = (
            session.get(EntityGraphRevision, uuid.UUID(str(revision_id)))
            if revision_id is not None
            else None
        )
        return ResolutionRunResult(run=root, candidates=[], graph_revision=revision)
    except ResolutionRunCancelled:
        assert_checkpoint_lease_or_rollback(session, checkpoint_store)
        persist_cancelled_resolution_run(session, run=run)
        if progress is not None:
            progress.cancelled()
        logger.info("entity resolution cycle %s cancelled by operator", run.id)
        return None
    except ResolutionRunLeaseLost:
        session.rollback()
        raise
    except Exception as exc:
        assert_checkpoint_lease_or_rollback(session, checkpoint_store)
        persist_failed_resolution_run(session, run=run, error=exc)
        raise


def _proposed_decision_count(session: Session, *, run: EntityResolutionRun) -> int:
    stmt = (
        select(func.count())
        .select_from(EntityResolutionDecision)
        .join(
            EntityResolutionRun,
            col(EntityResolutionRun.id) == col(EntityResolutionDecision.resolution_run_id),
        )
        .where(col(EntityResolutionDecision.project_id) == run.project_id)
        .where(col(EntityResolutionDecision.status) == RESOLUTION_DECISION_PROPOSED)
        .where(col(EntityResolutionRun.contract_id) == run.contract_id)
    )
    if run.entity_type_name != "*":
        stmt = stmt.where(col(EntityResolutionDecision.entity_type_name) == run.entity_type_name)
    if run.tenant_id is None:
        stmt = stmt.where(col(EntityResolutionDecision.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityResolutionDecision.tenant_id) == run.tenant_id)
    return int(session.exec(stmt).one())


__all__ = ["execute_queued_resolution_run"]
