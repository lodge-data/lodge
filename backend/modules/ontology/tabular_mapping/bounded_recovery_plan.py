"""Queue an input-pinned recovery without claiming that its outputs are certified."""

from copy import deepcopy

from sqlalchemy import text
from sqlmodel import col, select

from backend.models.tables.tabular_ontology import (
    TabularMaterializationPreparationCursor,
    TabularMaterializationRunCursor,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.async_runs import (
    ACTIVE_STATUSES,
    enqueue_materialization_run,
)
from backend.modules.ontology.projection.materialization_dependencies import (
    relationship_dependency_fingerprint,
)
from backend.modules.ontology.projection.materialization_run_cancellation import (
    BOUNDED_RECOVERY_OPTION,
)
from backend.modules.ontology.projection.materialization_semantics import (
    mapping_content_fingerprint,
    relationship_semantics_current,
)
from backend.modules.ontology.tabular_mapping.identifier_relationships import (
    identifier_target_namespace,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_contract import (
    definition_fingerprint,
    equivalent_value_definitions,
)
from backend.modules.ontology.tabular_mapping.output_repair_plan import latest_run, require_scope
from backend.modules.ontology.timeseries.cache_reuse_publication import _require_publication


def enqueue_bounded_recovery(
    session,
    *,
    mapping,
    table,
    checkpoint_id,
    publication_id,
    previous_definition_mapping_id,
    max_entities,
    max_index_changes,
    actor_id=None,
):
    """Pin retained evidence and budgets in the same transaction as queue admission.

    These are eligibility checks, not output certification. The leased recovery
    worker must verify all retained outputs before publishing a new baseline.
    No terminal history, source data or entity outputs are modified here.
    """
    if any(type(value) is not int or value < 0 for value in (max_entities, max_index_changes)):
        raise ValueError("Recovery requires explicit nonnegative entity and index-write budgets")
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"tabular-materialization:mapping:{mapping.id}"},
    )
    session.refresh(mapping, with_for_update=True)
    session.refresh(table, with_for_update=True)
    require_scope(mapping, table)
    config = mapping.mapping_config or {}
    if config.get("aggregation") != "time_series" or config.get("row_filter"):
        raise ValueError("Bounded recovery requires an unfiltered timeline mapping")
    if any(
        isinstance(relationship, dict) and identifier_target_namespace(relationship)
        for relationship in config.get("relationship_mappings") or []
    ):
        # Its graph replay reads targets through target mappings only.
        raise ValueError(
            "Bounded recovery cannot replay relationships resolved by identifier; "
            "materialize the mapping normally"
        )
    active = session.exec(
        select(TabularOntologyMaterializationRun.id)
        .where(
            TabularOntologyMaterializationRun.mapping_id == mapping.id,
            col(TabularOntologyMaterializationRun.status).in_(ACTIVE_STATUSES),
        )
        .limit(1)
    ).first()
    latest = latest_run(session, mapping)
    if active is not None or latest is None or latest.status not in {"failed", "cancelled"}:
        raise ValueError("Recovery requires a stopped latest materialization")
    if BOUNDED_RECOVERY_OPTION in (latest.execution_options or {}):
        raise ValueError("Resume the saved recovery; a new admission cannot reset its budget")
    checkpoint = session.get(TabularOntologyMaterializationRun, checkpoint_id)
    publication = session.get(TabularOntologyMaterializationRun, publication_id)
    previous = session.get(TabularOntologyMapping, previous_definition_mapping_id)
    if checkpoint is None or publication is None or previous is None:
        raise ValueError("Recovery evidence is missing")
    # Serialize publishing the reference with scratch reclamation. The reaper
    # rechecks pins in a fresh snapshot after obtaining this same owning-run lock.
    session.refresh(checkpoint, with_for_update=True)
    if checkpoint.status not in {"failed", "cancelled"} or checkpoint.lease_token is not None:
        raise ValueError("Recovery checkpoint must be a terminal interrupted run")
    if (
        previous.datatable_id,
        previous.project_id,
        previous.tenant_id,
        previous.project_branch_id,
    ) != (table.id, mapping.project_id, mapping.tenant_id, mapping.project_branch_id):
        raise ValueError("Retained timeline definitions are outside the mapping scope")
    proof, _ = _require_publication(mapping, table, publication, checkpoint)
    preparation = session.get(
        TabularMaterializationPreparationCursor, checkpoint.id, populate_existing=True
    )
    cursor = session.get(TabularMaterializationRunCursor, checkpoint.id, populate_existing=True)
    if (
        preparation is None
        or cursor is None
        or not preparation.preparation_complete
        or preparation.aggregation != "time_series"
        or not 0 < preparation.prepared_row_count <= max_entities
        or cursor.rows_committed != preparation.prepared_row_count
        or cursor.failure_count
        or cursor.failure_samples
        or cursor.restart_cleanup_pending
        or not relationship_semantics_current(checkpoint.execution_options, mapping)
    ):
        raise ValueError("Recovery requires a complete retained entity checkpoint within budget")
    dependencies = relationship_dependency_fingerprint(session, mapping=mapping)
    if (checkpoint.execution_options or {}).get(
        "relationship_dependency_fingerprint", []
    ) != dependencies:
        raise ValueError("Relationship inputs changed after the retained checkpoint")
    before = deepcopy(previous.mapping_config.get("time_series_properties", []))
    current = config.get("time_series_properties", [])
    if not equivalent_value_definitions(
        before,
        current,
        previous_fingerprint=definition_fingerprint(before),
        current_fingerprint=definition_fingerprint(current),
    ):
        raise ValueError("Retained timeline value definitions changed")
    count = preparation.prepared_row_count
    if proof.get("refs_checked") != count * len(current) or proof.get(
        "matrix_rows_checked"
    ) != count * len({p["timestamp_column"] for p in current}):
        raise ValueError("Published timeline coverage differs from retained checkpoint size")
    run = enqueue_materialization_run(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=mapping.tenant_id,
        actor_id=actor_id,
        trigger_kind="manual",
    )
    if run.id == latest.id or run.status not in ACTIVE_STATUSES:
        raise ValueError("Recovery did not obtain a new queued run")
    run.execution_options = {
        **run.execution_options,
        BOUNDED_RECOVERY_OPTION: {
            "version": 1,
            "checkpoint_run_id": str(checkpoint.id),
            "publication_run_id": str(publication.id),
            "previous_definition_mapping_id": str(previous.id),
            "previous_properties": before,
            "latest_prior_run_id": str(latest.id),
            "mapping_fingerprint": mapping_content_fingerprint(mapping),
            "source_transaction_id": str(table.live_transaction_id),
            "schema_fingerprint": mapping.schema_fingerprint,
            "prepared_generation": str(preparation.generation),
            "scratch_generation": str(cursor.scratch_generation),
            "prepared_rows": count,
            "stream_fingerprint": cursor.stream_fingerprint,
            "preparation_fingerprint": preparation.stream_fingerprint,
            "relationship_dependencies": dependencies,
            "property_index": {"max_entities": max_entities, "max_changes": max_index_changes},
        },
    }
    run.rows_total = count
    session.add(run)
    return run


def resume_bounded_recovery(
    session, *, mapping, table, prior_run_id, actor_id=None, reconstruct_verified=False
):
    """Queue a successor with the exact saved proof, before-images and budgets.

    A terminal attempt remains immutable. Retained proofs are revalidated by the
    successor's leased worker; copying them never certifies completion. Completed
    parents use the detached index worker's own retry path, not a graph replay.
    """
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"tabular-materialization:mapping:{mapping.id}"},
    )
    session.refresh(mapping, with_for_update=True)
    session.refresh(table, with_for_update=True)
    require_scope(mapping, table)
    prior = latest_run(session, mapping)
    if (
        prior is None
        or prior.id != prior_run_id
        or prior.status not in {"failed", "cancelled"}
        or prior.lease_token is not None
        or (prior.project_id, prior.tenant_id, prior.project_branch_id, prior.datatable_id)
        != (mapping.project_id, mapping.tenant_id, mapping.project_branch_id, table.id)
    ):
        raise ValueError("Only the latest terminal interrupted recovery may resume")
    active = session.exec(
        select(TabularOntologyMaterializationRun.id)
        .where(
            TabularOntologyMaterializationRun.mapping_id == mapping.id,
            col(TabularOntologyMaterializationRun.status).in_(ACTIVE_STATUSES),
        )
        .limit(1)
    ).first()
    plan = deepcopy((prior.execution_options or {}).get(BOUNDED_RECOVERY_OPTION))
    if (
        active is not None
        or not isinstance(plan, dict)
        or plan.get("version") != 1
        or plan.get("mapping_fingerprint") != mapping_content_fingerprint(mapping)
        or plan.get("source_transaction_id") != str(table.live_transaction_id)
        or plan.get("schema_fingerprint") != mapping.schema_fingerprint
        or prior.source_transaction_id != table.live_transaction_id
        or plan.get("relationship_dependencies")
        != relationship_dependency_fingerprint(session, mapping=mapping)
    ):
        raise ValueError("Saved recovery inputs changed or another run is active")
    index = plan.get("property_index")
    if (
        not isinstance(index, dict)
        or any(
            type(index.get(key)) is not int or index[key] < 0
            for key in ("max_entities", "max_changes")
        )
        or type(plan.get("prepared_rows")) is not int
        or not 0 < plan["prepared_rows"] <= index["max_entities"]
        or "progress" in index
    ):
        raise ValueError("Saved recovery budgets are invalid or indexing already started")
    if type(reconstruct_verified) is not bool:
        raise ValueError("Authenticated reconstruction must be explicitly selected")
    if reconstruct_verified or plan.get("kind") == "authenticated_source":
        from backend.modules.ontology.tabular_mapping.materialization import recovery_saved_entities

        recovery_saved_entities.require_authenticated_history(plan)
        plan["kind"] = "authenticated_source"
    successor = enqueue_materialization_run(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=mapping.tenant_id,
        actor_id=actor_id,
        trigger_kind="manual",
    )
    if successor.id == prior.id or successor.status not in ACTIVE_STATUSES:
        raise ValueError("Recovery did not obtain a new queued successor")
    successor.execution_options = {
        **successor.execution_options,
        BOUNDED_RECOVERY_OPTION: {
            **plan,
            "resume_parent_run_id": str(prior.id),
        },
    }
    successor.rows_total = plan["prepared_rows"]
    session.add(successor)
    return successor
