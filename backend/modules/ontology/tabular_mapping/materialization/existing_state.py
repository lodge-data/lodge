"""Pre-materialization lookups: prior contributions, entities, relationship cache."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import cast

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.knowledge.entities import Entity
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
)
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    MappingValidationError,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContribution,
    ExistingContributionCache,
    ExistingContributionRef,
    ReplacedTableLookup,
    lookup_existing_contributions,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_entities import (
    ExistingEntityCache,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_relationship_preload import (
    _preload_existing_tabular_relationships,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_relationships import (
    ExistingRelationshipCache,
)
from backend.modules.ontology.tabular_mapping.materialization.history import (
    datatable_has_prior_tabular_outputs,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _identity_values,
    _row_key,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    record_stage_timing,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_buffers import (
    TabularRelationshipRef,
)
from backend.modules.ontology.tabular_mapping.materialization.resume_identity import (
    prior_generation_entity_ids,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import (
    RowSource,
)
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.modules.ontology.tabular_mapping.materialization.scale_policy import (
    LARGE_MATERIALIZATION_ROWS,
)
from backend.modules.ontology.tabular_mapping.materialization.target_entities import (
    _load_entities_by_id,
)
from backend.modules.ontology.tabular_mapping.materialization.unresolved_targets import (
    unresolved_target_entity_types,
)
from backend.modules.ontology.tabular_mapping.replacement import replaced_chain


@dataclass
class ExistingMaterializationState:
    datatable_had_prior_tabular_contributions: bool
    existing: ExistingContributionCache
    existing_entities_by_id: ExistingEntityCache
    relationship_cache: ExistingRelationshipCache


def load_existing_materialization_state(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    validation: MappingValidation,
    rows: RowSource,
    relationship_projection_enabled: bool,
    resolved_relationship_mappings: list,
    stage_timings_sec: dict[str, float],
    skip_legacy_output_hydration: bool = False,
    skip_relationship_cache_preload: bool = False,
    restart_scratch: RunScratch | None = None,
    progress_callback: ProgressCallback | None = None,
) -> ExistingMaterializationState:
    stage_started = start_stage()
    replaced_tables = replaced_chain(session, mapping).datatable_ids
    # A replaced table's outputs are this mapping's predecessors to clean up,
    # even on the first run against a table that has none of its own.
    datatable_had_prior_tabular_contributions = True
    if not replaced_tables:
        datatable_had_prior_tabular_contributions = datatable_has_prior_tabular_outputs(
            session,
            datatable_id=datatable.id,
            project_id=datatable.project_id,
            tenant_id=tenant_id,
        )
    record_stage_timing(
        stage_timings_sec, "prior_tabular_contribution_check", stage_started, items=1
    )
    stage_started = start_stage()
    # Branch runs use windows too: ExistingEntityCache.prefetch branch-ensures
    # each loaded entity (keyed by the ORIGINAL id), so the up-front hydrate-
    # and-copy of every prior entity - which could put a large run past
    # the worker's memory ceiling in a single silent phase - is no longer the price
    # of running inside a branch.
    release_entity_windows = rows.count >= LARGE_MATERIALIZATION_ROWS
    entity_types = {
        validation.entity_type,
        *unresolved_target_entity_types(validation.relationship_mappings),
    }
    existing_initial = (
        {}
        if release_entity_windows
        else lookup_existing_contributions(
            session,
            datatable_id=datatable.id,
            entity_types=entity_types,
            tenant_id=tenant_id,
            project_id=mapping.project_id,
            stage_timings_sec=stage_timings_sec,
        )
    )
    record_stage_timing(
        stage_timings_sec,
        "existing_contribution_lookup",
        stage_started,
        items=len(existing_initial),
    )
    stage_started = start_stage()
    existing_entities = (
        {}
        if release_entity_windows or skip_legacy_output_hydration
        else _load_entities_by_id(
            session,
            entity_ids={
                row.entity_id for row in existing_initial.values() if row.entity_id is not None
            },
            tenant_id=tenant_id,
            project_id=mapping.project_id,
        )
    )
    record_stage_timing(
        stage_timings_sec, "existing_entity_load", stage_started, items=len(existing_entities)
    )
    stage_started = start_stage()
    has_reusable_archived_entities = _has_reusable_archived_entities(
        session,
        mapping=mapping,
        datatable=datatable,
        tenant_id=tenant_id,
        validation=validation,
    )

    def recover_missing(row_keys: list[str]) -> dict[str, ExistingContribution]:
        recovered: dict[str, ExistingContribution] = (
            {
                row_key: _recovered_prior_contribution(
                    mapping=mapping,
                    datatable=datatable,
                    tenant_id=tenant_id,
                    entity=entity,
                    row_key=row_key,
                )
                for row_key, entity in _load_reusable_archived_entities_for_keys(
                    session,
                    mapping=mapping,
                    datatable=datatable,
                    tenant_id=tenant_id,
                    validation=validation,
                    row_keys=row_keys,
                ).items()
            }
            if has_reusable_archived_entities
            else {}
        )
        if restart_scratch is not None:
            for row_key, entity_id in prior_generation_entity_ids(
                session,
                run_id=restart_scratch.run_id,
                current_generation=restart_scratch.generation,
                row_keys=set(row_keys) - set(recovered),
            ).items():
                recovered[row_key] = ExistingContributionRef(
                    row_key=row_key,
                    entity_id=entity_id,
                )
        return recovered

    reusable_entities_by_row_key = (
        {}
        if release_entity_windows
        else _load_reusable_archived_entities(
            session,
            mapping=mapping,
            datatable=datatable,
            tenant_id=tenant_id,
            validation=validation,
            rows=rows,
            excluded_row_keys=set(existing_initial),
        )
    )
    record_stage_timing(
        stage_timings_sec,
        "archived_entity_identity_load",
        stage_started,
        items=len(reusable_entities_by_row_key),
    )
    stage_started = start_stage()
    if current_project_branch_id() is not None:
        existing_entities = _branch_entity_working_copies(session, existing_entities)
        reusable_entities_by_row_key = {
            row_key: ensure_branch_entity(session, entity, allow_archived=True)
            for row_key, entity in reusable_entities_by_row_key.items()
        }
    for row_key, entity in reusable_entities_by_row_key.items():
        existing_initial[row_key] = _recovered_prior_contribution(
            mapping=mapping,
            datatable=datatable,
            tenant_id=tenant_id,
            entity=entity,
            row_key=row_key,
        )
        existing_entities[entity.id] = entity
    record_stage_timing(
        stage_timings_sec,
        "existing_entity_branch_copy",
        stage_started,
        items=len(reusable_entities_by_row_key),
    )
    existing = ExistingContributionCache(
        session,
        datatable_id=datatable.id,
        entity_types=entity_types,
        tenant_id=tenant_id,
        project_id=mapping.project_id,
        initial=existing_initial,
        release_windows=release_entity_windows,
        recover_missing=recover_missing,
        scratch_run_id=restart_scratch.run_id if restart_scratch is not None else None,
        scratch_generation=restart_scratch.generation if restart_scratch is not None else None,
        progress_callback=progress_callback,
        stage_timings_sec=stage_timings_sec,
        replaced_tables=(
            ReplacedTableLookup(datatable_ids=replaced_tables, validation=validation)
            if replaced_tables
            else None
        ),
    )
    existing_entity_cache = ExistingEntityCache(
        session,
        project_id=mapping.project_id,
        tenant_id=tenant_id,
        initial=existing_entities,
        release_windows=release_entity_windows,
    )
    stage_started = start_stage()
    # Large row-per-entity reruns prefetch direct edges alongside each write
    # window. Preloading every edge requires another full source scan and keeps
    # the whole relationship ORM graph resident until the row loop finishes.
    release_relationship_windows = release_entity_windows
    initial_relationships = cast(
        dict[tuple[uuid.UUID, uuid.UUID, str], TabularRelationshipRef],
        (
            {}
            if release_relationship_windows or skip_legacy_output_hydration
            else _preload_existing_tabular_relationships(
                session,
                project_id=mapping.project_id,
                tenant_id=tenant_id,
                datatable_id=datatable.id,
                validation=validation,
                rows=rows,
                existing_contributions=existing,
                existing_entities_by_id=existing_entity_cache,
                resolved_relationship_mappings=resolved_relationship_mappings,
            )
            if (
                relationship_projection_enabled
                and resolved_relationship_mappings
                and not skip_relationship_cache_preload
            )
            else {}
        ),
    )
    relationship_cache = ExistingRelationshipCache(
        session,
        project_id=mapping.project_id,
        tenant_id=tenant_id,
        initial=initial_relationships,
        release_windows=release_relationship_windows,
    )
    record_stage_timing(
        stage_timings_sec,
        "relationship_cache_preload",
        stage_started,
        items=len(initial_relationships),
    )
    return ExistingMaterializationState(
        datatable_had_prior_tabular_contributions=datatable_had_prior_tabular_contributions,
        existing=existing,
        existing_entities_by_id=existing_entity_cache,
        relationship_cache=relationship_cache,
    )


def _load_reusable_archived_entities(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    validation: MappingValidation,
    rows: RowSource,
    excluded_row_keys: set[str],
) -> dict[str, Entity]:
    # The common case has no archived entity to revive. Do the indexed
    # existence check before hashing every source identity into a giant set;
    # this removes an entire source pass from fresh runs and ordinary reruns.
    if not _has_reusable_archived_entities(
        session,
        mapping=mapping,
        datatable=datatable,
        tenant_id=tenant_id,
        validation=validation,
    ):
        return {}

    row_keys: set[str] = set()
    for identity_tuple in rows.iter_columns(validation.identity_columns):
        row = dict(zip(validation.identity_columns, identity_tuple))
        try:
            identities = _identity_values(
                row,
                validation.identity_columns,
                allow_blank_values=validation.allow_blank_identity_values,
            )
        except MappingValidationError:
            # The row loop records the complete per-row failure. Recovery is a
            # lookup optimization and must not promote it to a run-level error.
            continue
        row_keys.add(_row_key(datatable.id, identities))
    row_keys.difference_update(excluded_row_keys)
    if not row_keys:
        return {}

    return _load_reusable_archived_entities_for_keys(
        session,
        mapping=mapping,
        datatable=datatable,
        tenant_id=tenant_id,
        validation=validation,
        row_keys=sorted(row_keys),
    )


def _has_reusable_archived_entities(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    validation: MappingValidation,
) -> bool:
    archived_stmt = (
        select(Entity.id)
        .where(col(Entity.project_id) == mapping.project_id)
        .where(col(Entity.entity_type) == validation.entity_type)
        .where(col(Entity.source_mapping_id) == mapping.id)
        .where(col(Entity.source_asset_id) == datatable.id)
        .where(col(Entity.archived_at).is_not(None))
        .where(col(Entity.source_identity_key).is_not(None))
        .where(owned_by_clause(Entity, mapping.project_branch_id))
        .limit(1)
    )
    archived_stmt = (
        archived_stmt.where(col(Entity.tenant_id).is_(None))
        if tenant_id is None
        else archived_stmt.where(col(Entity.tenant_id) == tenant_id)
    )
    return session.execute(archived_stmt).first() is not None


def _load_reusable_archived_entities_for_keys(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    validation: MappingValidation,
    row_keys: list[str],
) -> dict[str, Entity]:
    if not row_keys:
        return {}
    branch_id = mapping.project_branch_id
    reusable: dict[str, Entity] = {}
    ordered_keys = sorted(row_keys)
    for offset in range(0, len(ordered_keys), 5_000):
        stmt = (
            select(Entity)
            .where(col(Entity.project_id) == mapping.project_id)
            .where(col(Entity.entity_type) == validation.entity_type)
            .where(col(Entity.source_mapping_id) == mapping.id)
            .where(col(Entity.source_asset_id) == datatable.id)
            .where(col(Entity.source_identity_key).in_(ordered_keys[offset : offset + 5_000]))
            .where(col(Entity.archived_at).is_not(None))
            .where(owned_by_clause(Entity, branch_id))
            .order_by(col(Entity.created_at), col(Entity.id))
        )
        stmt = (
            stmt.where(col(Entity.tenant_id).is_(None))
            if tenant_id is None
            else stmt.where(col(Entity.tenant_id) == tenant_id)
        )
        for entity in session.exec(stmt):
            row_key = entity.source_identity_key
            if row_key is None:
                continue
            if row_key in reusable:
                raise RuntimeError(
                    "multiple archived entities share one source identity; repair is required"
                )
            reusable[row_key] = entity
    return reusable


def _recovered_prior_contribution(
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    entity: Entity,
    row_key: str,
) -> EntityTabularContribution:
    """Present an archived source identity to the normal entity upsert path.

    This object is deliberately session-local and is never persisted. The row
    loop replaces it with the current run's complete contribution after it
    revives the archived entity.
    """
    return EntityTabularContribution(
        tenant_id=tenant_id,
        project_id=mapping.project_id,
        project_branch_id=mapping.project_branch_id,
        datatable_id=datatable.id,
        mapping_id=mapping.id,
        materialization_run_id=uuid.uuid4(),
        entity_id=entity.id,
        row_key=row_key,
        source_columns={},
        identity_values={},
    )


def _branch_entity_working_copies(
    session: Session,
    entities_by_id: dict[uuid.UUID, Entity],
) -> dict[uuid.UUID, Entity]:
    """Copy inherited entities into the checked-out branch before rows mutate them.

    Re-materialization updates the entities it resolves to in place. A coach
    mapping resolving to 248 entities an earlier Main run had created processed
    all 40,623 identities and only then died at flush with "cannot mutate a Main
    resource from this branch", discarding every one of them.

    The keys stay the ORIGINAL entity ids even though a working copy has a new
    one: every read is ``existing_entities_by_id[contribution.entity_id]`` and
    those contributions were written against Main. Re-keying by the copy's id
    would turn each lookup into a miss, and a miss creates a second entity for a
    row that already has one.
    """

    return {
        entity_id: ensure_branch_entity(session, entity, allow_archived=True)
        for entity_id, entity in entities_by_id.items()
    }


__all__ = ["ExistingMaterializationState", "load_existing_materialization_state"]
