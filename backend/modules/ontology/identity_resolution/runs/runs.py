"""Orchestration for contract-backed identity-resolution runs."""

from __future__ import annotations

import logging
import uuid
from collections import Counter
from time import perf_counter
from typing import TYPE_CHECKING, Any

from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_REVIEW,
    RESOLUTION_RUN_RUNNING,
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    RESOLUTION_STRATEGY_DISABLED,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.active_revision_access import (
    active_entity_graph_revision_id,
)
from backend.modules.ontology.document_authority import (
    backfill_document_authority_identifier_claims_for_project,
)
from backend.modules.ontology.document_context_identifiers.claims import (
    backfill_document_context_identifier_claims_for_project,
)
from backend.modules.ontology.identity_resolution.auditing.accuracy_metrics import (
    activation_config_requires_audit,
    contract_activation_audit_metrics,
)
from backend.modules.ontology.identity_resolution.candidates.accepted_candidates import (
    accepted_merge_application_plan,
)
from backend.modules.ontology.identity_resolution.candidates.candidate_compaction import (
    compact_resolution_candidates,
    dedupe_review_candidate_rows,
    prune_moot_review_candidates,
)
from backend.modules.ontology.identity_resolution.candidates.candidate_retention import (
    should_persist_decision_candidate,
)
from backend.modules.ontology.identity_resolution.candidates.component_validation import (
    apply_component_validation_stats,
    hold_relationship_collapsing_auto_merges,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_reconciliation import (
    contract_uses_embedding_ann,
    run_resolution_embedding_preflight,
)
from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
    MODEL_REQUESTER_KEY,
    resolution_requester_authority,
    uses_model_asset,
)
from backend.modules.ontology.identity_resolution.candidates.run_candidates import (
    build_candidate_results,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    adjudicator_available,
    learned_scorer_remote_url,
)
from backend.modules.ontology.identity_resolution.claims.claims import (
    backfill_identifier_claims_for_project,
)
from backend.modules.ontology.identity_resolution.common import (
    _active_entity_count,
)
from backend.modules.ontology.identity_resolution.decisions.decisions import (
    _write_candidate_decisions,
)
from backend.modules.ontology.identity_resolution.revisions.revision_lifecycle import (
    active_entity_graph_revision_needs_refresh,
)
from backend.modules.ontology.identity_resolution.revisions.revision_read_model_sync import (
    complete_pending_read_model,
)
from backend.modules.ontology.identity_resolution.revisions.revisions import (
    create_entity_graph_revision,
)
from backend.modules.ontology.identity_resolution.runs.activation_gates import (
    evaluate_activation_gates,
)
from backend.modules.ontology.identity_resolution.runs.contract_preflight import (
    validated_resolution_contract as _validated_resolution_contract,
)
from backend.modules.ontology.identity_resolution.runs.durable_decisions import (
    write_streamed_decisions,
)
from backend.modules.ontology.identity_resolution.runs.execution_fence import (
    assert_checkpoint_lease_or_rollback,
)
from backend.modules.ontology.identity_resolution.runs.progress import (
    ResolutionRunProgress,
    clear_preflight_operation,
    start_preflight_operation,
)
from backend.modules.ontology.identity_resolution.runs.run_completion import (
    complete_resolution_run,
    effective_resolution_engine,
)
from backend.modules.ontology.identity_resolution.runs.run_failures import (
    persist_cancelled_resolution_run,
    persist_failed_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.run_leases import ResolutionRunLeaseLost
from backend.modules.ontology.identity_resolution.runs.specialization_apply import (
    EMPTY_SPECIALIZATION_STATS,
    apply_specialization_relationships,
)
from backend.modules.ontology.identity_resolution.runs.streamed_hard_id import (
    classify_streamed_hard_identifier_spool,
    hard_identifier_candidate_pair_count,
    prepare_streamed_hard_identifier_preflight,
    suppress_streamed_reconciliation_application,
    write_streamed_hard_identifier_run_decisions,
)
from backend.modules.ontology.identity_resolution.statistics import (
    refresh_identifier_claim_statistics,
)
from backend.modules.ontology.identity_resolution.statistics import (
    refresh_identity_resolution_statistics as _refresh_identity_resolution_statistics,
)
from backend.modules.ontology.identity_resolution.types import (
    ResolutionRunCancelled,
    ResolutionRunResult,
)

if TYPE_CHECKING:
    from backend.modules.ontology.identity_resolution.durable_checkpoints import (
        ResolutionCheckpointStore,
    )
    from backend.modules.ontology.identity_resolution.runs.progress import SessionFactory
from backend.modules.ontology.tabular_mapping.identifiers.claims import (
    backfill_source_defined_identifier_claims_for_project,
)

logger = logging.getLogger(__name__)


def validated_resolution_contract(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    contract_id: uuid.UUID | None = None,
    entity_type_name: str | None = None,
    actor_id: uuid.UUID | None = None,
) -> tuple[EntityResolutionContract, str]:
    """Keep the established testable dependency seam around extracted preflight."""

    return _validated_resolution_contract(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        contract_id=contract_id,
        entity_type_name=entity_type_name,
        actor_id=actor_id,
        adjudicator_check=adjudicator_available,
        legacy_scorer_url=learned_scorer_remote_url,
    )


def run_contract_resolution(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    contract_id: uuid.UUID | None = None,
    entity_type_name: str | None = None,
    actor_id: uuid.UUID | None = None,
    apply_auto_merge: bool = True,
    compile_graph_revision: bool = True,
    refresh_drifted_active_revision: bool = True,
    embedding_safety_cap_multiplier: int = 1,
    embedding_frontier_entity_ids: set[uuid.UUID] | None = None,
    include_sql_blocking: bool = True,
    run: EntityResolutionRun | None = None,
    progress: ResolutionRunProgress | None = None,
    checkpoint_store: ResolutionCheckpointStore | None = None,
    durable_session_factory: SessionFactory | None = None,
    cycle_run_id: uuid.UUID | None = None,
    reuse_open_reviews: bool = False,
) -> ResolutionRunResult:
    """Run the canonical scalable identity-resolution flow.

    ``refresh_drifted_active_revision`` compiles a refresh revision when the
    active revision's stored membership count no longer matches the live
    graph and the run itself changes nothing. Only a caller that activates
    whatever revision comes back wants that repair. The fixpoint controller
    activates only revisions that apply decisions, so it passes ``False``.

    ``embedding_safety_cap_multiplier`` (>= 1) scales the per-entity ANN
    reservoir for the embedding blocking lane. The iterative fixpoint controller
    raises it on a saturated pass so dense duplicate packets are captured in a
    few passes; single-shot callers leave it at 1 (the calibrated base).

    ``run`` executes against an existing, already-committed queued row (the
    async worker path) instead of creating one; ``progress`` streams live stage
    progress to that row through short side-session writes. Because those side
    writes UPDATE the same run row, this function keeps the run row untouched
    by the pipeline transaction between the initial (committed) running
    transition and the finalize block -- a mid-pipeline run mutation would hold
    the row lock and deadlock the run against its own progress writes.

    ``durable_session_factory`` gives worker-backed runs the same short-transaction
    durability for streamed terminal decisions. Synchronous callers omit it and
    retain all-or-nothing transaction semantics.
    """
    worker_backed = durable_session_factory is not None

    try:
        contract, engine = validated_resolution_contract(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            contract_id=contract_id if run is None else run.contract_id,
            entity_type_name=entity_type_name,
            actor_id=actor_id,
        )
    except Exception as exc:
        if run is not None:
            assert_checkpoint_lease_or_rollback(session, checkpoint_store)
            persist_failed_resolution_run(session, run=run, error=exc)
        raise

    evaluation_revision_id = active_entity_graph_revision_id(
        session,
        project_id=project_id,
    )
    start_metadata = {
        "scoring_backend": engine,
        "contract_strategy": contract.strategy,
        "candidate_storage_policy": dict(contract.candidate_storage_policy or {}),
        "revision_first": True,
        "evaluation_graph_revision_id": (
            str(evaluation_revision_id) if evaluation_revision_id is not None else None
        ),
    }
    if cycle_run_id is not None:
        start_metadata["resolution_cycle"] = {"cycle_run_id": str(cycle_run_id)}
    if run is None:
        if uses_model_asset(contract.splink_blocking_config or {}):
            start_metadata[MODEL_REQUESTER_KEY] = resolution_requester_authority(
                session,
                actor_id=actor_id,
                project_id=project_id,
                tenant_id=tenant_id,
                cycle_run_id=cycle_run_id,
                blocking_config=contract.splink_blocking_config or {},
                contract_id=contract.id,
                contract_version=contract.version,
            )
        run = EntityResolutionRun(
            tenant_id=tenant_id,
            project_id=project_id,
            contract_id=contract.id,
            contract_version=contract.version,
            entity_type_name=contract.entity_type_name,
            status=RESOLUTION_RUN_RUNNING,
            engine=engine,
            started_at=utcnow(),
            created_by=actor_id,
            counts={},
            metadata_json=start_metadata,
        )
        session.add(run)
        session.flush()
        if durable_session_factory is not None:
            # Streamed decisions use independent transactions and therefore need
            # their parent pass row visible before candidate construction begins.
            session.commit()
    else:
        # Worker path: the row was committed as queued by the API. Mark it
        # running and COMMIT immediately so the row lock is released -- the
        # progress reporter UPDATEs this row from separate sessions and must
        # never wait on the pipeline transaction.
        run.status = RESOLUTION_RUN_RUNNING
        run.engine = engine
        run.contract_version = contract.version
        run.started_at = utcnow()
        run.metadata_json = {**dict(run.metadata_json or {}), **start_metadata}
        session.add(run)
        session.commit()

    # Metadata accumulated during the pipeline and applied to the run row only
    # in the finalize block (see the lock-discipline note in the docstring).
    metadata_updates: dict[str, Any] = {}
    try:
        run_started = perf_counter()
        stage_timings: dict[str, float] = {}
        inserted_claims = 0
        _progress_stage(progress, "preflight")
        if contract.strategy != RESOLUTION_STRATEGY_DISABLED:
            # A previous activation may have committed its graph but not
            # finished denormalizing it (cancel, crash, deploy). Everything
            # below reads ``archived_at`` directly, so finish that first.
            stage_started = perf_counter()
            complete_pending_read_model(
                session, project_id=project_id, run_progress=progress, run_actor_id=actor_id
            )
            _record_stage_timing(stage_timings, "entity_read_model_completion", stage_started)
            start_preflight_operation(progress, "identity_statistics")
            stage_started = perf_counter()
            _refresh_identity_resolution_statistics(session, project_id=project_id)
            _record_stage_timing(stage_timings, "identity_statistics_refresh", stage_started)
            start_preflight_operation(progress, "identifier_claim_backfill")
            stage_started = perf_counter()
            if (contract.metadata_json or {}).get("source_defined"):
                inserted_claims = backfill_source_defined_identifier_claims_for_project(
                    session,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    entity_type_name=contract.entity_type_name,
                )
                inserted_claims += backfill_document_context_identifier_claims_for_project(
                    session,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    entity_type_name=contract.entity_type_name,
                )
                authority_result = backfill_document_authority_identifier_claims_for_project(
                    session,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    entity_type_name=contract.entity_type_name,
                )
                inserted_claims += int(authority_result.get("affected_claims") or 0)
            else:
                inserted_claims = backfill_identifier_claims_for_project(
                    session,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    entity_type_name=contract.entity_type_name,
                )
            refresh_identifier_claim_statistics(session, inserted_claims=inserted_claims)
            _record_stage_timing(stage_timings, "identifier_claim_backfill", stage_started)
            if worker_backed:
                if progress is not None:
                    progress.checkpoint()
                # Claims, their authorization assignments, and their domain event
                # are an idempotent preflight checkpoint. Commit them before later
                # stages so transaction-scoped claim ownership does not block
                # materialization for the rest of a long resolution pass.
                session.commit()
            stage_started = perf_counter()
            if contract_uses_embedding_ann(contract):
                _progress_stage(progress, "embedding")
                start_preflight_operation(progress, "embedding_backfill")
                # Denominator first: without it the stage renders as a spinner
                # and an elapsed clock, which cannot distinguish 5% from 95% or
                # a slow embed from a wedged one.
                if progress is not None:
                    progress.embedding_total_set(
                        _active_entity_count(
                            session,
                            tenant_id=tenant_id,
                            project_id=project_id,
                            entity_type_name=contract.entity_type_name,
                        )
                    )
            run_resolution_embedding_preflight(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                contract=contract,
                actor_id=run.created_by,
                requester_authority=(run.metadata_json or {}).get(MODEL_REQUESTER_KEY),
                batch_checkpoint=progress.checkpoint if progress is not None else None,
                on_batch=(
                    (lambda stats: progress.embedding_progress_set(int(stats.get("entities") or 0)))
                    if progress is not None
                    else None
                ),
            )
            _record_stage_timing(stage_timings, "entity_embedding_preflight", stage_started)
        start_preflight_operation(progress, "active_entity_count")
        stage_started = perf_counter()
        entity_count = _active_entity_count(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type_name=contract.entity_type_name,
        )
        _record_stage_timing(stage_timings, "active_entity_count", stage_started)
        clear_preflight_operation(progress)
        stage_started = perf_counter()
        activation_audit_metrics = (
            contract_activation_audit_metrics(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                contract=contract,
            )
            if activation_config_requires_audit(contract.activation_gate_config)
            else {}
        )
        _record_stage_timing(stage_timings, "activation_audit_metrics", stage_started)
        preflight_reusable = False
        preflight_candidates: list[EntityResolutionCandidate] = []
        preflight_stats: dict[str, object] = {}
        preflight_action_counts: Counter[str] = Counter()
        streamed_hard_spool = False
        activation_preflight_enabled = _should_preflight_activation_gates(
            contract, apply_auto_merge=apply_auto_merge
        )
        if activation_preflight_enabled:
            start_preflight_operation(progress, "activation_candidates")
            stage_started = perf_counter()
            streamed_preflight = prepare_streamed_hard_identifier_preflight(
                session,
                run=run,
                contract=contract,
                active_revision_id=evaluation_revision_id,
                reuse_open_reviews=reuse_open_reviews,
            )
            if streamed_preflight is None:
                preflight_candidates, preflight_stats, preflight_action_counts = (
                    build_candidate_results(
                        session,
                        run=run,
                        contract=contract,
                        persist_candidates=False,
                        include_probabilistic_candidates=False,
                        progress=progress,
                        checkpoint_store=checkpoint_store,
                    )
                )
            else:
                preflight_stats, preflight_action_counts = streamed_preflight
                streamed_hard_spool = True
                if progress is not None:
                    progress.checkpoint()
            _record_stage_timing(stage_timings, "activation_preflight_candidates", stage_started)
            clear_preflight_operation(progress)
            stage_started = perf_counter()
            preflight_gate = evaluate_activation_gates(
                contract=contract,
                run_stats=preflight_stats,
                action_counts=preflight_action_counts,
                apply_auto_merge=apply_auto_merge,
                audit_metrics=activation_audit_metrics,
            )
            _record_stage_timing(stage_timings, "activation_preflight_gate", stage_started)
            if preflight_gate.blocked:
                if streamed_hard_spool:
                    suppress_streamed_reconciliation_application(preflight_stats)
                _record_stage_timing(stage_timings, "total", run_started)
                # Finalize zone: the last progress write happens before the run
                # row is mutated, so the side writes never contend on its lock.
                _progress_stage(progress, "finalize")
                run.metadata_json = {
                    **dict(run.metadata_json or {}),
                    "candidate_summary": preflight_stats,
                    "activation_gate": preflight_gate.to_metadata(),
                    "activation_audit_metrics": activation_audit_metrics,
                    "resolution_stage_timings_sec": stage_timings,
                    "activation_preflight": {
                        "evaluated": True,
                        "blocked": True,
                        "candidate_persistence_skipped": True,
                    },
                    "graph_revision_id": None,
                    "graph_revision_status": None,
                }
                complete_resolution_run(
                    session,
                    run=run,
                    candidates=preflight_candidates,
                    run_stats=preflight_stats,
                    action_counts=preflight_action_counts,
                    activation_gate=preflight_gate,
                    activation_audit_metrics=activation_audit_metrics,
                    entity_count=entity_count,
                    inserted_claims=inserted_claims,
                    decisions_created=0,
                    streamed_candidate_count=(
                        hard_identifier_candidate_pair_count(preflight_stats)
                        if streamed_hard_spool
                        else 0
                    ),
                    graph_changing_decisions=0,
                    revision=None,
                )
                return ResolutionRunResult(run=run, candidates=[], graph_revision=None)
            preflight_reusable = _can_reuse_preflight_candidates(
                contract=contract,
                candidates=preflight_candidates,
                action_counts=preflight_action_counts,
            )
        else:
            stage_started = perf_counter()
            streamed_preflight = prepare_streamed_hard_identifier_preflight(
                session,
                run=run,
                contract=contract,
                active_revision_id=evaluation_revision_id,
                reuse_open_reviews=reuse_open_reviews,
            )
            if streamed_preflight is not None:
                preflight_stats, preflight_action_counts = streamed_preflight
                streamed_hard_spool = True
                if progress is not None:
                    progress.checkpoint()
                _record_stage_timing(stage_timings, "candidate_build", stage_started)

        if streamed_hard_spool:
            run_stats, action_counts, component_validation = (
                classify_streamed_hard_identifier_spool(
                    session,
                    run=run,
                    preflight_stats=preflight_stats,
                    preflight_action_counts=preflight_action_counts,
                )
            )
            candidates = []
            stage_timings.setdefault("candidate_build", 0.0)
        elif preflight_reusable:
            candidates = preflight_candidates
            run_stats = _mark_reused_preflight_stats(preflight_stats)
            action_counts = preflight_action_counts
            stage_timings["candidate_build"] = 0.0
        else:
            stage_started = perf_counter()

            def flush_terminal_candidates(
                batch: list[EntityResolutionCandidate],
            ) -> int:
                return write_streamed_decisions(
                    session,
                    durable_session_factory=durable_session_factory,
                    run=run,
                    candidates=batch,
                    actor_id=actor_id,
                    stage_timings=stage_timings,
                )

            candidates, run_stats, action_counts = build_candidate_results(
                session,
                run=run,
                contract=contract,
                persist_candidates=True,
                include_probabilistic_candidates=True,
                embedding_safety_cap_multiplier=embedding_safety_cap_multiplier,
                embedding_frontier_entity_ids=embedding_frontier_entity_ids,
                include_sql_blocking=include_sql_blocking,
                progress=progress,
                checkpoint_store=checkpoint_store,
                reuse_open_reviews=reuse_open_reviews,
                flush_terminal_candidates=flush_terminal_candidates,
            )
            _record_stage_timing(stage_timings, "candidate_build", stage_started)
        stage_started = perf_counter()
        if not streamed_hard_spool:
            component_validation = hold_relationship_collapsing_auto_merges(
                session,
                run=run,
                contract=contract,
                candidates=candidates,
            )
        apply_component_validation_stats(
            action_counts=action_counts,
            run_stats=run_stats,
            validation=component_validation,
        )
        _record_stage_timing(stage_timings, "component_validation", stage_started)
        # Computed locally rather than assigned to run.engine here: dirtying the
        # run row mid-pipeline would take its lock (see the docstring), and
        # complete_resolution_run derives the same effective engine at finalize.
        effective_engine = effective_resolution_engine(run.engine, run_stats)
        _record_stage_timing(stage_timings, "preflight_total", run_started)
        _progress_stage(progress, "decisions")
        stage_started = perf_counter()
        activation_gate = evaluate_activation_gates(
            contract=contract,
            run_stats=run_stats,
            action_counts=action_counts,
            apply_auto_merge=apply_auto_merge,
            audit_metrics=activation_audit_metrics,
        )
        _record_stage_timing(stage_timings, "activation_gate", stage_started)
        if apply_auto_merge and activation_gate.blocked:
            # Withheld merges must be loud: a run that completes while
            # silently refusing to merge reads as a no-op resolution.
            logger.warning(
                "Resolution activation gate blocked auto-merge for %s (project %s): %s",
                contract.entity_type_name,
                run.project_id,
                "; ".join(activation_gate.reasons or ["unspecified"]),
            )
        effective_apply_auto_merge = apply_auto_merge and not activation_gate.blocked
        stage_started = perf_counter()
        probabilistic_stats = run_stats.get("probabilistic")
        streamed_decisions_created = int(
            (
                probabilistic_stats.get("streamed_decisions_written")
                if isinstance(probabilistic_stats, dict)
                else 0
            )
            or 0
        )
        streamed_frontier_entity_ids: set[uuid.UUID] = set()
        streamed_candidate_count = streamed_decisions_created
        streamed_graph_changing_decisions: int | None = None
        streamed_reconciliation_run_ids: list[uuid.UUID] = []
        streamed_reconciliation_count = 0
        if streamed_hard_spool:
            streamed_result = write_streamed_hard_identifier_run_decisions(
                session,
                durable_session_factory=durable_session_factory,
                run=run,
                contract=contract,
                actor_id=actor_id,
                apply_auto_merge=effective_apply_auto_merge,
                stage_timings=stage_timings,
                progress=progress,
                run_stats=run_stats,
            )
            decisions_created = streamed_result.decisions_created
            streamed_candidate_count = streamed_result.candidate_count
            streamed_graph_changing_decisions = streamed_result.graph_changing_decisions
            streamed_frontier_entity_ids = streamed_result.frontier_entity_ids
            streamed_reconciliation_run_ids = streamed_result.reconciliation_run_ids
            streamed_reconciliation_count = streamed_result.reconciliation_count
        else:
            decisions_created = streamed_decisions_created + _write_candidate_decisions(
                session,
                run=run,
                candidates=candidates,
                actor_id=actor_id,
                apply_auto_merge=effective_apply_auto_merge,
                stage_timings=stage_timings,
            )
        _record_stage_timing(stage_timings, "decision_write", stage_started)
        metadata_updates.update(
            {
                "candidate_summary": run_stats,
                "activation_gate": activation_gate.to_metadata(),
                "activation_audit_metrics": activation_audit_metrics,
                "scoring_backend": effective_engine,
                "resolution_stage_timings_sec": stage_timings,
            }
        )
        _progress_stage(progress, "apply")
        revision = None
        if streamed_hard_spool:
            graph_changing_candidates = None
            assert streamed_graph_changing_decisions is not None
            graph_changing_decisions = streamed_graph_changing_decisions
            reconciliation_decision_ids: list[uuid.UUID] = []
            reconciliation_count = streamed_reconciliation_count
            revision_application_decisions = graph_changing_decisions
        else:
            accepted_merge_plan = accepted_merge_application_plan(
                session,
                run=run,
                candidates=candidates,
                enabled=effective_apply_auto_merge,
            )
            graph_changing_candidates = accepted_merge_plan.graph_changing_candidates
            graph_changing_decisions = len(graph_changing_candidates)
            reconciliation_decision_ids = accepted_merge_plan.reconciliation_decision_ids
            reconciliation_count = accepted_merge_plan.reconciliation_count
            revision_application_decisions = accepted_merge_plan.revision_application_decisions
        refresh_stale_revision = (
            compile_graph_revision
            and not graph_changing_decisions
            and (
                reconciliation_count > 0
                or (
                    refresh_drifted_active_revision
                    and active_entity_graph_revision_needs_refresh(
                        session,
                        tenant_id=tenant_id,
                        project_id=project_id,
                    )
                )
            )
        )
        if compile_graph_revision and (graph_changing_decisions or refresh_stale_revision):
            stage_started = perf_counter()
            revision = create_entity_graph_revision(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                source_kind="entity_resolution_run",
                source_run_id=run.id,
                source_run_ids=(streamed_reconciliation_run_ids if streamed_hard_spool else None),
                source_decision_ids=reconciliation_decision_ids,
                accepted_candidates=graph_changing_candidates,
                actor_id=actor_id,
                label=f"Entity resolution run {run.id}",
            )
            _record_stage_timing(stage_timings, "graph_revision_compile", stage_started)
        stage_started = perf_counter()
        # Specialization verdicts create specialization_of relationships (not merges),
        # auto-applied like an accepted merge when application is enabled.
        specialization_stats = (
            apply_specialization_relationships(
                session,
                run=run,
                candidates=candidates,
                actor_id=actor_id,
            )
            if effective_apply_auto_merge
            else dict(EMPTY_SPECIALIZATION_STATS)
        )
        _record_stage_timing(stage_timings, "specialization_apply", stage_started)
        # Finalize zone: last progress write, then compaction (which only reads
        # candidate tables), then the single run-row metadata/counts update.
        _progress_stage(progress, "finalize")
        stage_started = perf_counter()
        candidate_compaction = compact_resolution_candidates(
            session,
            run=run,
            contract=contract,
        )
        _record_stage_timing(stage_timings, "candidate_compaction", stage_started)
        if progress is not None:
            # Compaction and the review-queue prune are each one project-scale
            # statement; this boundary is where a cancel between them lands.
            # It must stay ahead of the run-row mutation below: a progress
            # write after the pipeline has locked that row would self-deadlock.
            progress.checkpoint()
        stage_started = perf_counter()
        # Not scoped to this run: the point is the rows earlier runs parked in
        # review and that a later decision or merge has since answered.
        review_queue_prune = prune_moot_review_candidates(session, run=run)
        _record_stage_timing(stage_timings, "review_queue_prune", stage_started)
        stage_started = perf_counter()
        # After pruning what is answered, collapse what is merely repeated: a
        # review row settles nothing, so every pass re-proposes the same pair.
        review_queue_dedupe = dedupe_review_candidate_rows(session, run=run)
        _record_stage_timing(stage_timings, "review_queue_dedupe", stage_started)
        metadata_updates.update(
            {
                "specialization_apply": specialization_stats,
                "review_queue_prune": review_queue_prune,
                "review_queue_dedupe": review_queue_dedupe,
                "activation_preflight": {
                    "evaluated": _should_preflight_activation_gates(
                        contract,
                        apply_auto_merge=apply_auto_merge,
                    ),
                    "blocked": False,
                    "candidate_persistence_skipped": preflight_reusable,
                },
                "graph_revision_id": str(revision.id) if revision is not None else None,
                "graph_revision_status": revision.status if revision is not None else None,
                "graph_revision_refresh_reason": (
                    "accepted_merge_not_materialized"
                    if reconciliation_count and refresh_stale_revision
                    else (
                        "active_read_model_membership_count_changed"
                        if refresh_stale_revision
                        else None
                    )
                ),
                "accepted_merge_reconciliations": reconciliation_count,
            }
        )
        run.metadata_json = {**dict(run.metadata_json or {}), **metadata_updates}
        stage_started = perf_counter()
        complete_resolution_run(
            session,
            run=run,
            candidates=candidates,
            run_stats=run_stats,
            action_counts=action_counts,
            activation_gate=activation_gate,
            activation_audit_metrics=activation_audit_metrics,
            entity_count=entity_count,
            inserted_claims=inserted_claims,
            decisions_created=decisions_created,
            streamed_candidate_count=streamed_candidate_count,
            graph_changing_decisions=graph_changing_decisions,
            revision=revision,
            candidate_compaction=candidate_compaction,
            accepted_merge_reconciliations=reconciliation_count,
            revision_application_decisions=revision_application_decisions,
        )
        _record_stage_timing(stage_timings, "run_completion", stage_started)
        _record_stage_timing(stage_timings, "total", run_started)
        run.metadata_json = {
            **dict(run.metadata_json or {}),
            "resolution_stage_timings_sec": stage_timings,
        }
        session.add(run)
        session.flush()
        frontier_entity_ids = streamed_frontier_entity_ids | {
            entity_id
            for candidate in candidates
            for entity_id in (candidate.source_entity_id, candidate.candidate_entity_id)
            if entity_id is not None
        }
        return ResolutionRunResult(
            run=run,
            # Aggregate-first storage may compact decision-backed rows after
            # this run has used them. The result still reports the complete
            # generated set; persistence policy belongs in run metadata, not
            # in the caller-visible computation result.
            candidates=candidates,
            graph_revision=revision,
            frontier_entity_ids=frontier_entity_ids,
        )
    except ResolutionRunCancelled:
        # Operator cancel observed by a cooperative check (stage boundary or
        # scoring batch): discard the pipeline transaction exactly like a
        # failure, but persist the run as cancelled -- it is not an error.
        assert_checkpoint_lease_or_rollback(session, checkpoint_store)
        persist_cancelled_resolution_run(session, run=run)
        raise
    except ResolutionRunLeaseLost:
        session.rollback()
        raise
    except Exception as exc:
        if metadata_updates:
            # Preserve the pipeline metadata accumulated so far in the failed-run
            # record (the snapshot reads the in-memory run before rollback). Best
            # effort: an expired run on an aborted transaction must not raise here
            # and mask the original pipeline error.
            try:
                run.metadata_json = {**dict(run.metadata_json or {}), **metadata_updates}
            except Exception:
                logger.debug(
                    "could not merge pipeline metadata into failed run %s",
                    run.id,
                    exc_info=True,
                )
        assert_checkpoint_lease_or_rollback(session, checkpoint_store)
        persist_failed_resolution_run(session, run=run, error=exc)
        raise


def _progress_stage(progress: ResolutionRunProgress | None, name: str) -> None:
    if progress is not None:
        progress.stage(name)


def _should_preflight_activation_gates(
    contract: EntityResolutionContract,
    *,
    apply_auto_merge: bool,
) -> bool:
    if not apply_auto_merge:
        return False
    if not contract.activation_gate_config:
        return False
    return contract.strategy != RESOLUTION_STRATEGY_DISABLED


def _can_reuse_preflight_candidates(
    *,
    contract: EntityResolutionContract,
    candidates: list[EntityResolutionCandidate],
    action_counts: Counter[str],
) -> bool:
    if contract.strategy != RESOLUTION_STRATEGY_DETERMINISTIC_ONLY:
        return False
    if sum(action_counts.values()) != len(candidates):
        return False
    for action, count in action_counts.items():
        if count <= 0:
            continue
        if should_persist_decision_candidate(
            contract,
            action,
            default_retain_actions={RESOLUTION_CANDIDATE_REVIEW},
        ):
            return False
    return True


def _mark_reused_preflight_stats(run_stats: dict[str, object]) -> dict[str, object]:
    relabeled = dict(run_stats)
    for key in ("hard_identifier", "composite_key"):
        summary = relabeled.get(key)
        if not isinstance(summary, dict):
            continue
        if summary.get("candidate_persistence") != "preflight_only":
            continue
        relabeled[key] = {
            **summary,
            "candidate_persistence": "transient_decision_inputs",
        }
    return relabeled


def _record_stage_timing(
    stage_timings: dict[str, float],
    stage_name: str,
    started: float,
) -> None:
    stage_timings[stage_name] = round(perf_counter() - started, 6)
