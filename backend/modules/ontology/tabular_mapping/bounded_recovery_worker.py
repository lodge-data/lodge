"""Verify retained outputs and restore a baseline through the normal leased worker."""

from contextlib import ExitStack
from time import monotonic
from uuid import UUID

from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.identity_resolution.runs.automatic_runs import (
    mapping_resolution_entity_type,
    request_resolution_after_materialization,
)
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    mark_projection_stage,
)
from backend.modules.ontology.tabular_mapping.common import _ResolvedRelationshipMapping
from backend.modules.ontology.tabular_mapping.identifier_relationships import (
    identifier_target_namespace,
)
from backend.modules.ontology.tabular_mapping.materialization.completion_events import (
    _record_materialization_outputs,
)
from backend.modules.ontology.tabular_mapping.materialization.projection import (
    start_tabular_materialization_projection,
)
from backend.modules.ontology.tabular_mapping.materialization.provenance import (
    _tabular_lineage_emitter,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_graph_verification import (
    completed_graph_counts,
    recover_retained_graph,
    revalidate_graph_proof,
    revalidate_source_graph_proof,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source import (
    RecoveryReadLimit,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_verification import (
    verify_retained_outputs,
)
from backend.modules.ontology.tabular_mapping.materialization.source_snapshot import (
    materialization_source_snapshot,
)
from backend.modules.ontology.tabular_mapping.materialization.target_identity_types import (
    target_column_types,
)
from backend.modules.ontology.tabular_mapping.materialization.target_mapping_lookup import (
    lookup_target_mapping,
)
from backend.modules.ontology.tabular_mapping.property_index_work import certify_index_work
from backend.modules.ontology.tabular_mapping.validation import core as validation_core
from backend.modules.ontology.timeseries.cache_completion import record_cache_completion
from backend.modules.ontology.timeseries.cache_normalized import rebuild_normalized_cache
from backend.modules.ontology.timeseries.cache_reuse_publication import publish_cache_reuse


def recover_materialization(
    session,
    *,
    run,
    mapping,
    datatable,
    phase_checkpoint,
    progress_callback,
    terminal_state,
    context,
    policy,
    actor_id,
):
    """No replay fallback: every phase verifies existing outputs or bounded derived work."""
    if (run.execution_options or {}).get("bounded_recovery", {}).get("kind") == "source_timeline":
        from backend.modules.ontology.tabular_mapping.timeline_recovery_worker import (
            recover_timeline,
        )

        return recover_timeline(
            session,
            run=run,
            mapping=mapping,
            datatable=datatable,
            phase_checkpoint=phase_checkpoint,
            progress_callback=progress_callback,
            terminal_state=terminal_state,
            context=context,
            policy=policy,
            actor_id=actor_id,
        )
    if phase_checkpoint is None or terminal_state is None or progress_callback is None:
        raise ValueError("Bounded recovery requires a leased cancellable materialization worker")
    if run.status != "running" or run.lease_token is None:
        raise ValueError("Bounded recovery requires a running lease")
    if policy.mode == "disabled" or context.get("ontology_contract_mode") == "entities_only":
        raise ValueError("Current projection policy does not permit this graph recovery")
    plan = run.execution_options["bounded_recovery"]
    publication = session.get(TabularOntologyMaterializationRun, UUID(plan["publication_run_id"]))
    if publication is None:
        raise ValueError("Retained completed cache publication is missing")

    current_progress = ("recovery.initializing", 0, None)
    next_cancel_check = 0.0

    def report(stage, processed=None, total=None):
        nonlocal current_progress, next_cancel_check
        current_progress = (stage, processed, total)
        progress_callback(stage, processed, total)
        next_cancel_check = monotonic() + 1.0

    def check_cancel():
        nonlocal next_cancel_check
        # Completed-stage callbacks force a progress write. Source loops may
        # check millions of observations; poll cooperatively once a second,
        # while every phase commit retains its independent lease/cancel fence.
        if monotonic() >= next_cancel_check:
            progress_callback(*current_progress)
            next_cancel_check = monotonic() + 1.0

    snapshot = materialization_source_snapshot(session, datatable=datatable, run=run)
    validation = validation_core.validate_tabular_ontology_mapping(
        session,
        datatable=snapshot,
        tenant_id=run.tenant_id,
        mapping_config=mapping.mapping_config,
        allow_stale_schema=False,
    )
    resolved = []
    for rel in validation.relationship_mappings:
        if identifier_target_namespace(rel) is not None:
            # Recovery replays one target mapping's rows; the plan refuses these.
            raise ValueError("Recovery cannot replay a relationship matched by identifier")
        target = lookup_target_mapping(
            session,
            project_id=mapping.project_id,
            tenant_id=mapping.tenant_id,
            rel=rel,
        )
        if target is None:
            raise ValueError("Recovery relationship target mapping is unavailable")
        resolved.append(
            _ResolvedRelationshipMapping(
                rel,
                target,
                {},
                target_identity_types=target_column_types(
                    session,
                    target,
                    check=check_cancel,
                    current_source=True,
                ),
            )
        )
    projection, entity_envelope, relationship_envelope = start_tabular_materialization_projection(
        session,
        mapping=mapping,
        datatable=datatable,
        run=run,
        validation_entity_type=validation.entity_type,
        tenant_id=run.tenant_id,
        actor_id=actor_id,
        context=context,
        projection_policy_id=policy.policy_id,
        projection_trigger_kind="manual",
        projection_stage_statuses=None,
        projection_metadata={"recovery_checkpoint_run_id": plan["checkpoint_run_id"]},
    )
    shared = dict(
        run=run,
        mapping=mapping,
        table=datatable,
        check_cancel=check_cancel,
        phase_checkpoint=phase_checkpoint,
        progress_callback=report,
    )
    with ExitStack() as recovery_scope:
        reconstructed = plan.get("kind") == "authenticated_source"
        if reconstructed:
            from backend.modules.ontology.tabular_mapping.materialization import (
                recovery_authenticated_source,
            )

            entities, graph, revalidate = recovery_scope.enter_context(
                recovery_authenticated_source.authenticated_source_outputs(
                    session,
                    **shared,
                    validation=validation,
                    resolved=resolved,
                    entity_envelope=entity_envelope,
                    relationship_envelope=relationship_envelope,
                )
            )
        else:
            entities = verify_retained_outputs(
                session,
                **shared,
                validation=validation,
                projection_envelope=entity_envelope,
            )
            graph = completed_graph_counts(run.execution_options["bounded_recovery"], entities)
            reuse_graph = graph is not None
            if not reuse_graph:
                graph = recover_retained_graph(
                    session,
                    **shared,
                    validation=validation,
                    resolved=resolved,
                    projection_envelope=relationship_envelope,
                    verified_entity_counts=entities,
                    limits=RecoveryReadLimit(),
                )
        publish_cache_reuse(
            session,
            mapping=mapping,
            table=datatable,
            run=run,
            publication=publication,
            previous_properties=plan["previous_properties"],
            phase_checkpoint=phase_checkpoint,
            progress_callback=report,
        )
        cache = rebuild_normalized_cache(
            session,
            mapping_id=mapping.id,
            tenant_id=run.tenant_id,
            now=utcnow(),
            verify_only=True,
            checkpoint=lambda *_: phase_checkpoint(),
            progress=report,
        )
        record_cache_completion(session, mapping=mapping, run=run, result=cache)
        phase_checkpoint()
        # Revalidate after cache work. A resumed complete graph combines its fresh
        # source/target check with this revision pass, without repairing outputs.
        if reconstructed:
            revalidate()
        else:
            verify_retained_outputs(
                session,
                **shared,
                validation=validation,
                projection_envelope=entity_envelope,
            )
            if reuse_graph:
                graph = revalidate_source_graph_proof(
                    session,
                    **shared,
                    validation=validation,
                    limits=RecoveryReadLimit(),
                    resolved=resolved,
                    projection_envelope=relationship_envelope,
                    verified_entity_counts=entities,
                )
            else:
                revalidate_graph_proof(
                    session,
                    **shared,
                    resolved=resolved,
                    projection_envelope=relationship_envelope,
                    verified_entity_counts=entities,
                )
        assert graph is not None
        index = plan["property_index"]
        if graph["entities"] > index["max_entities"]:
            raise ValueError("Verified outputs exceed the bounded property-index budget")
        selected = certify_index_work(
            session,
            parent=run,
            generation=UUID(plan["scratch_generation"]),
            rows_total=graph["entities"],
            force_full=True,
        )
        if selected != graph["entities"]:
            raise ValueError("Recovery index selection differs from verified entity coverage")
        run.execution_options = {
            **run.execution_options,
            "property_index_work_pending": {
                "rows_total": graph["entities"],
                "generation": plan["scratch_generation"],
            },
        }
        counts = dict(
            row_count=plan["prepared_rows"],
            entity_count=graph["entities"],
            relationship_count=graph["relationships"],
        )
        _publish_recovery(
            session,
            run=run,
            mapping=mapping,
            datatable=datatable,
            projection=projection,
            context=context,
            actor_id=actor_id,
            counts=counts,
            graph=graph,
            entities=entities,
        )
        for key, value in counts.items():
            setattr(run, key, value)
        run.rows_processed = run.rows_total = counts["row_count"]
        run.failed_row_count, run.failures, run.error = 0, [], None
        run.unresolved_target_count = graph["unresolved"]
        session.add(run)
        terminal_state.record("completed")
        return run


def _publish_recovery(
    session,
    *,
    run,
    mapping,
    datatable,
    projection,
    context,
    actor_id,
    counts,
    graph,
    entities,
):
    details = {
        "verified_existing": True,
        **counts,
        "identifier_claims": entities["claims"],
        "unresolved_targets": graph["unresolved"],
    }
    for stage in ("entity_projection", "deterministic_relationship_projection"):
        mark_projection_stage(session, projection, stage=stage, status="completed", details=details)
    # The interrupted attempt committed these entities without reaching its
    # completion, so it never asked for their resolution.
    resolution = request_resolution_after_materialization(
        session,
        tenant_id=run.tenant_id,
        project_id=mapping.project_id,
        entity_type_name=mapping_resolution_entity_type(mapping.mapping_config),
        changed_entity_count=counts["entity_count"],
        actor_id=actor_id,
        materialization_run_id=run.id,
        mapping_id=mapping.id,
    )
    mark_projection_stage(
        session,
        projection,
        stage="entity_resolution",
        status=resolution.stage_status,
        details=resolution.details,
    )
    for stage in (
        "profile_consolidation",
        "inferred_relationship_projection",
        "review_decisions",
        "stale_cleanup",
    ):
        mark_projection_stage(
            session,
            projection,
            stage=stage,
            status="skipped",
            details={"reason": "Existing outputs preserved during bounded recovery"},
        )
    complete_projection_run(session, projection, metadata={"bounded_recovery": details})
    materialization = _record_materialization_outputs(
        session,
        run=run,
        mapping=mapping,
        datatable=datatable,
        tenant_id=run.tenant_id,
        actor_id=actor_id,
        projection_run=projection,
        materialization_context=context,
        lineage_emitter=_tabular_lineage_emitter(
            materialization_context=context, actor_id=actor_id
        ),
        **counts,
        failure_count=0,
        materialization_status="completed",
    )
    projection.metadata_json = {
        **projection.metadata_json,
        "output_materialization_id": str(materialization.id),
    }
    session.add(projection)
