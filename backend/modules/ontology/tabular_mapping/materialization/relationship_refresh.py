"""Relationship refresh: re-resolve a mapping's relationships without rewriting entities.

A mapping's relationships depend on its targets' outputs as well as its own
source. When only the targets change (a target mapping rematerialized, a
merge repaired its contributions), the full rebuild that would pick the change
up rewrites every entity, claim, time-series ref and edge, which takes hours on
a large table. A relationship refresh keeps the completed parent run's entities
and, for every source row, resolves the relationship targets with the same
code a full run uses:

- an edge with its evidence already present is observed and left untouched;
- a missing edge or evidence row is written exactly as a full run writes it;
- this mapping's relationship outputs no longer produced (the row now resolves
  elsewhere or not at all) are removed by the regular relationship cleanup.

Entities, identifier claims, property values, provenance and time-series
outputs are the parent's and are not touched. (Entity reuse,
``entity_reuse.certified_entity_baseline``, cannot do this: it serves only the
compiled bundled row path and still runs every entity stage.) The refresh certifies against
its parent (``output_parent_run_id``) the way an output repair does.

Admission requires an unchanged source transaction, mapping and schema since a
completed parent. Shapes the refresh cannot reproduce identically refuse up
front, before any write: join-table, self-referential and placeholder-creating
relationships, semantic fact lifts, inferred relationships, bundled relationship
outputs and branch mappings.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from typing import Any

from sqlalchemy import String, cast, exists, literal, text, tuple_
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import is_main_owned, main_namespace_ids_sql
from backend.models.base import utcnow
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.entity_profiles.shared import EntityProfileMaterializationSummary
from backend.modules.ontology.inferred_relationships.contracts import (
    InferredRelationshipProjectionSummary,
)
from backend.modules.ontology.projection.materialization_baseline import (
    RELATIONSHIP_REFRESH_OPTION,
    UNFINISHED_RUN_STATUSES,
    mapping_unchanged_since,
    not_superseded_attempt,
)
from backend.modules.ontology.projection.materialization_semantics import (
    MAPPING_CONTENT_FINGERPRINT_OPTION,
    mapping_content_fingerprint,
    relationship_semantics_current,
)
from backend.modules.ontology.read_models.maintenance import maintain_tabular_read_model
from backend.modules.ontology.relationship_contributions.tabular_assertions import (
    tabular_assertion_id,
)
from backend.modules.ontology.semantic_fact_lift.summary import SemanticFactLiftProjectionSummary
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    _EntityEndpointRef,
)
from backend.modules.ontology.tabular_mapping.lineage import (
    current_reference_ids,
    mapping_dependency_ids,
)
from backend.modules.ontology.tabular_mapping.materialization.cleanup_relationship_outputs import (
    delete_stale_relationship_outputs,
)
from backend.modules.ontology.tabular_mapping.materialization.cleanup_types import (
    StaleCleanupSummary,
)
from backend.modules.ontology.tabular_mapping.materialization.completion import (
    complete_tabular_materialization,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContributionCache,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    record_stage_timing,
    report_progress,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.relationships import (
    PendingTabularRelationship,
)
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunEntityRef
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.timeseries.cache_completion import (
    CACHE_COMPLETION,
    cache_completion_current,
)


def relationship_refresh_parent_id(run: TabularOntologyMaterializationRun) -> uuid.UUID | None:
    """The completed run whose entities a relationship refresh keeps, if this is one."""

    plan = (run.execution_options or {}).get(RELATIONSHIP_REFRESH_OPTION)
    if isinstance(plan, Mapping) and plan.get("parent_run_id"):
        return uuid.UUID(str(plan["parent_run_id"]))
    return None


def relationship_refresh_base(
    session: Session, latest: TabularOntologyMaterializationRun | None
) -> TabularOntologyMaterializationRun | None:
    """The run a new refresh builds on: the latest, or an interrupted refresh's parent.

    A failed or cancelled run that never opened its projection run wrote no
    output: every entity, contribution, provenance and edge write carries that
    projection's id and commits with or after it, across all lease attempts
    (``start_tabular_materialization_projection``). Such a run (a rebuild that
    ran out of memory while preparing rows, a queued run an operator cancelled)
    leaves the outputs before it exactly as they were, so it is passed over.
    Retention never removes the evidence this relies on: it keeps each
    projector's newest projection run, and the runs passed over have none, so
    the first run that does keeps its record.

    An interrupted refresh only added relationship outputs (its deletions run
    last), so retrying it against the same parent is exact; requiring a full
    rebuild instead would cost the hours a refresh exists to save.
    """

    if latest is None:
        return None
    base = _latest_run_that_may_have_written(session, latest)
    if base is None or base.status not in UNFINISHED_RUN_STATUSES:
        return base
    parent_id = relationship_refresh_parent_id(base)
    if parent_id is None:
        return base
    return session.get(TabularOntologyMaterializationRun, parent_id)


def _latest_run_that_may_have_written(
    session: Session, latest: TabularOntologyMaterializationRun
) -> TabularOntologyMaterializationRun | None:
    run = TabularOntologyMaterializationRun
    opened_projection = exists().where(
        OntologyProjectionRun.metadata_json["tabular_materialization_run_id"].astext
        == cast(run.id, String)
    )
    return session.exec(
        select(run)
        .where(
            run.mapping_id == latest.mapping_id,
            tuple_(col(run.created_at), col(run.id))
            <= tuple_(literal(latest.created_at), literal(latest.id)),
            not_superseded_attempt(),
            ~(col(run.status).in_(UNFINISHED_RUN_STATUSES) & ~opened_projection),
        )
        .order_by(col(run.created_at).desc(), col(run.id).desc())
        .limit(1)
    ).first()


def require_relationship_refresh_parent(
    *,
    latest: TabularOntologyMaterializationRun | None,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
) -> TabularOntologyMaterializationRun:
    """The run a refresh may build on, or ``ValueError`` saying what to run instead."""

    if not is_main_owned(mapping):
        raise ValueError(
            "Relationship refresh runs on Main mappings; materialize this branch mapping normally."
        )
    if latest is None or latest.status != "completed":
        raise ValueError(
            "Relationship refresh needs a completed run of this mapping; materialize it first."
        )
    if latest.failed_row_count or latest.failures:
        raise ValueError(
            "The latest run reported row failures; rebuild the mapping before refreshing "
            "its relationships."
        )
    if (
        latest.source_transaction_id is None
        or latest.source_transaction_id != datatable.live_transaction_id
    ):
        raise ValueError(
            "The source table changed since the latest run; materialize it normally to pick "
            "up the new rows."
        )
    if latest.schema_fingerprint != mapping.schema_fingerprint or not mapping_unchanged_since(
        latest, mapping
    ):
        raise ValueError("The mapping changed since the latest run; materialize it normally.")
    if not relationship_semantics_current(latest.execution_options, mapping):
        raise ValueError(
            "The latest run predates the current relationship identity; rebuild the mapping."
        )
    return latest


def relationship_refresh_refusal(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    validation: MappingValidation,
    include_inferred_relationships: bool,
) -> str | None:
    """Why this mapping's relationships cannot be refreshed in place, if they cannot.

    Read from the validated configuration, so a refusal happens before the
    run opens a projection or writes anything.
    """

    if not validation.relationship_mappings:
        return "The mapping has no relationships to refresh."
    if include_inferred_relationships:
        return "Inferred relationships require a full materialization."
    if validation.semantic_fact_lifts:
        return "Semantic fact lifts require a full materialization."
    for relationship in validation.relationship_mappings:
        name = str(relationship.get("relationship_type") or "relationship")
        if relationship.get("join_table_id"):
            return f"{name} resolves through a join table; materialize the mapping normally."
        if relationship.get("unresolved_target_policy", "skip") != "skip":
            return f"{name} creates placeholder targets; materialize the mapping normally."
        if _targets_own_entities(
            session, relationship, mapping=mapping, datatable=datatable, validation=validation
        ):
            return f"{name} targets this mapping's own entities; materialize the mapping normally."
    bundled = session.execute(
        text("SELECT 1 FROM tabular_relationship_bundles WHERE mapping_id = :mapping LIMIT 1"),
        {"mapping": mapping.id},
    ).first()
    if bundled is not None:
        return "The mapping stores bundled relationship outputs; materialize it normally."
    return None


def _targets_own_entities(
    session: Session,
    relationship: Mapping[str, Any],
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    validation: MappingValidation,
) -> bool:
    """Whether target lookup resolves this relationship to the mapping itself."""

    if relationship.get("target_mapping_id"):
        # A self-relationship may store an earlier version of this mapping.
        stored = mapping_dependency_ids({"relationship_mappings": [relationship]})
        return (
            mapping.id
            in current_reference_ids(
                session, stored, project_id=mapping.project_id, tenant_id=mapping.tenant_id
            ).values()
        )
    return (
        str(relationship.get("target_datatable_id") or "") == str(datatable.id)
        and relationship.get("target_entity_type") in (None, validation.entity_type)
        and list(relationship.get("target_identity_columns") or [])
        == list(validation.identity_columns)
    )


class RefreshPriorOutputs:
    """The parent run's entities and the relationship evidence already stored."""

    def __init__(
        self,
        session: Session,
        *,
        existing: ExistingContributionCache,
        project_id: uuid.UUID,
        tenant_id: uuid.UUID | None,
    ) -> None:
        self._session = session
        self._existing = existing
        self._project_id = project_id
        self._tenant_id = tenant_id
        #: The current window's stored assertion ids (``prefetch_relationship_evidence``).
        self._assertion_ids: set[uuid.UUID] = set()

    def entity_refs(self, row_keys: set[str]) -> dict[str, RunEntityRef]:
        # The parent run's live contributions only: an archived row is not a
        # source the parent materialized.
        self._existing.prefetch(row_keys, recover_archived=False)
        refs: dict[str, RunEntityRef] = {}
        for row_key in row_keys:
            prior = self._existing.get(row_key)
            if prior is None or prior.entity_id is None or prior.id is None:
                continue
            refs[row_key] = RunEntityRef(
                entity=_EntityEndpointRef(
                    id=prior.entity_id, project_id=self._project_id, tenant_id=self._tenant_id
                ),
                contribution_id=prior.id,
                is_new=False,
            )
        return refs

    def prefetch_relationship_evidence(self, contribution_keys: set[str]) -> None:
        wanted = [tabular_assertion_id(key) for key in contribution_keys]
        if not wanted:
            self._assertion_ids = set()
            return
        self._assertion_ids = set(
            self._session.execute(
                text(
                    "SELECT assertion_id FROM tabular_relationship_assertions "
                    f"WHERE branch_scope_id = ANY({main_namespace_ids_sql()}) "
                    "AND assertion_id = ANY(CAST(:ids AS uuid[]))"
                ),
                {"ids": [str(value) for value in wanted]},
            ).scalars()
        )

    def relationship_present(
        self,
        *,
        edge: Any,
        relationship_key: str,
        assertion_id: uuid.UUID,
        contribution_ids: Mapping[str, uuid.UUID],
    ) -> bool:
        if isinstance(edge, PendingTabularRelationship) and not edge.persisted:
            return False
        return (
            contribution_ids.get(relationship_key) is not None
            or assertion_id in self._assertion_ids
        )


def finalize_relationship_refresh(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run: TabularOntologyMaterializationRun,
    parent: TabularOntologyMaterializationRun,
    validation: MappingValidation,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    row_result: MaterializedRows,
    projection_run: Any,
    relationship_projection_envelope: Any,
    context: dict[str, Any],
    lineage_emitter: Any,
    progress_callback: ProgressCallback | None,
    phase_checkpoint: Callable[[], None] | None,
    stage_timings_sec: dict[str, float],
    deferred_terminal_state: Any,
) -> TabularOntologyMaterializationRun:
    """Remove relationship outputs the source no longer produces, then complete."""

    deleted_contributions = deleted_edges = 0
    if not row_result.failure_count:
        # A failed row's relationships were not observed; cleanup would read
        # them as no longer produced, so a run with failures deletes nothing.
        report_progress(progress_callback, "stale_cleanup", 0, None)
        stage_started = start_stage()
        deleted_contributions, deleted_edges = delete_stale_relationship_outputs(
            session,
            mapping=mapping,
            datatable=datatable,
            tenant_id=tenant_id,
            relationship_projection_envelope=relationship_projection_envelope,
            row_result=row_result,
            relationship_ledger_mode=row_result.relationship_ledger_mode,
            predecessor_relationship_mapping_ids=[],
            stage_timings_sec=stage_timings_sec,
            progress_callback=progress_callback,
            phase_checkpoint=phase_checkpoint,
        )
        record_stage_timing(
            stage_timings_sec,
            "stale_cleanup",
            stage_started,
            items=deleted_contributions + deleted_edges,
        )
    cleanup_summary = StaleCleanupSummary(
        stale_entity_key_count=0,
        stale_orphan_entity_count=0,
        stale_type_mismatched_entity_count=0,
        stale_relationship_contribution_count=deleted_contributions,
        stale_relationship_edge_count=deleted_edges,
        predecessor_mapping_ids=[],
        predecessor_relationship_mapping_ids=[],
        stage_timings_sec={},
    )
    semantic_fact_lift_summary = SemanticFactLiftProjectionSummary()
    inference_summary = InferredRelationshipProjectionSummary(
        skipped_reason="a relationship refresh keeps inferred relationships as they are"
    )
    maintain_tabular_read_model(
        session,
        row_result=row_result,
        cleanup_summary=cleanup_summary,
        semantic_fact_lift_summary=semantic_fact_lift_summary,
        inference_summary=inference_summary,
    )
    completed = complete_tabular_materialization(
        session,
        run=run,
        mapping=mapping,
        datatable=datatable,
        tenant_id=tenant_id,
        actor_id=actor_id,
        projection_run=projection_run,
        relationship_projection_envelope=relationship_projection_envelope,
        relationship_projection_enabled=True,
        profile_consolidation_deferred=validation.profile_consolidation_mode == "deferred",
        profile_summary=EntityProfileMaterializationSummary(
            profiles_materialized=0, profiles_refreshed=0, profiles_reused=parent.entity_count
        ),
        inference_summary=inference_summary,
        semantic_fact_lift_summary=semantic_fact_lift_summary,
        cleanup_summary=cleanup_summary,
        materialization_context=context,
        lineage_emitter=lineage_emitter,
        row_count=row_result.row_count,
        entity_count=parent.entity_count,
        relationship_count=row_result.relationship_count,
        identifier_claim_count=0,
        failure_count=row_result.failure_count,
        failures=row_result.failures,
        unresolved_target_count=row_result.unresolved_target_count(),
        unresolved_target_samples=row_result.unresolved_targets.samples,
        projection_skipped_stages={
            "entities": "a relationship refresh keeps the parent run's entities",
        },
        changed_entity_count=0,
        stage_timings_sec=stage_timings_sec,
        deferred_terminal_state=deferred_terminal_state,
        progress_callback=progress_callback,
    )
    _certify_against_parent(
        completed,
        mapping=mapping,
        parent=parent,
        summary={
            "deleted_contributions": deleted_contributions,
            "deleted_edges": deleted_edges,
        },
    )
    return completed


def _certify_against_parent(
    run: TabularOntologyMaterializationRun,
    *,
    mapping: TabularOntologyMapping,
    parent: TabularOntologyMaterializationRun,
    summary: dict[str, int],
) -> None:
    """The refresh's outputs are the parent's entities plus its own relationships."""

    options = {
        **(run.execution_options or {}),
        "output_parent_run_id": str(parent.id),
        MAPPING_CONTENT_FINGERPRINT_OPTION: mapping_content_fingerprint(mapping),
    }
    plan = dict(options.get(RELATIONSHIP_REFRESH_OPTION) or {})
    options[RELATIONSHIP_REFRESH_OPTION] = {
        **plan,
        **summary,
        "completed_at": utcnow().isoformat(),
    }
    parent_options = parent.execution_options or {}
    carried = ["identity_certificate", "property_index_coverage"]
    if cache_completion_current(mapping, parent):
        carried.append(CACHE_COMPLETION)
    for name in carried:
        if name in parent_options and name not in options:
            options[name] = parent_options[name]
    run.execution_options = options


__all__ = [
    "RefreshPriorOutputs",
    "finalize_relationship_refresh",
    "relationship_refresh_base",
    "relationship_refresh_parent_id",
    "relationship_refresh_refusal",
    "require_relationship_refresh_parent",
]
