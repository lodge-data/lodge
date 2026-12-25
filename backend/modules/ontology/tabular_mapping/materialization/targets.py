"""Target lookup helpers for tabular ontology materialization."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    MappingValidationError,
    _EntityEndpointRef,
    _ResolvedRelationshipMapping,
    _tenant_filter,
)
from backend.modules.ontology.tabular_mapping.identifier_relationships import (
    identifier_target_namespace,
)
from backend.modules.ontology.tabular_mapping.materialization.direct_target_window import (
    DirectTargetWindow,
)
from backend.modules.ontology.tabular_mapping.materialization.foreign_target_access import (
    ForeignTargetAccessCache,
    withheld_relationship,
)
from backend.modules.ontology.tabular_mapping.materialization.identifier_links import (
    IdentifierWindow,
    WindowKey,
    identifier_resolved_relationship,
)
from backend.modules.ontology.tabular_mapping.materialization.join_match_build import (
    open_prepared_join_target_store,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import ProgressCallback
from backend.modules.ontology.tabular_mapping.materialization.relationship_target_preload import (
    DIRECT_TARGET_PRELOAD_BYTE_BUDGET,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import (
    RowSource,
)
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.modules.ontology.tabular_mapping.materialization.target_entities import (
    _bounded_target_identity_index,
    _estimated_target_cache_bytes,
    _load_bounded_relationship_target_entities,
    _mapping_entity_type,
)
from backend.modules.ontology.tabular_mapping.materialization.target_hydration import (
    hydrate_relationship_target_cursors,
)
from backend.modules.ontology.tabular_mapping.materialization.target_identity_types import (
    target_column_types,
)
from backend.modules.ontology.tabular_mapping.materialization.target_mapping_lookup import (
    lookup_target_mapping as _lookup_target_mapping,
)
from backend.modules.ontology.tabular_mapping.materialization.target_mapping_lookup import (
    target_mapping_version_ids,
)


def _relationship_targets_without_materialized_entities(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    validation: MappingValidation,
    foreign_access: ForeignTargetAccessCache,
    mapping_id: uuid.UUID | None = None,
) -> list[str]:
    missing: list[str] = []
    seen: set[uuid.UUID] = set()
    for rel in validation.relationship_mappings:
        if identifier_target_namespace(rel) is not None:
            # Matched by identifier claim, never by one mapping's rows.
            continue
        target_mapping = _lookup_target_mapping(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            rel=rel,
        )
        if target_mapping is None or target_mapping.id in seen:
            continue
        if (
            target_mapping.project_id != project_id
            and not foreign_access.get(target_mapping.project_id).readable
        ):
            # Its rows stay unresolved; the run says nothing about that project.
            continue
        seen.add(target_mapping.id)
        if mapping_id is not None and target_mapping.id == mapping_id:
            # Self-referential relationship (org charts, parent links):
            # this run materializes the target entities itself, so
            # requiring pre-existing contributions would deadlock. Another
            # mapping on the same table is an ordinary target whose
            # entities must already exist.
            continue
        target_table = session.get(DataTable, target_mapping.datatable_id)
        if target_table is not None and target_table.row_count == 0:
            continue
        # Any VERSION's contributions count (a superseded version's
        # entities are the same entities), but only within the target
        # mapping's entity type: one table may feed several active
        # mappings with different entity types, and another type's
        # contributions must not satisfy this check.
        stmt = (
            select(EntityTabularContribution.id)
            .join(Entity, col(Entity.id) == col(EntityTabularContribution.entity_id))
            .where(col(EntityTabularContribution.datatable_id) == target_mapping.datatable_id)
            .where(col(Entity.entity_type) == _mapping_entity_type(target_mapping))
            .limit(1)
        )
        stmt = _tenant_filter(stmt, EntityTabularContribution, tenant_id)
        contribution_id = session.execute(stmt).first()
        identity_matches = contribution_id is not None and _latest_contribution_matches_identity(
            session,
            target_mapping=target_mapping,
            tenant_id=tenant_id,
        )
        if contribution_id is None or not identity_matches:
            target_name = target_mapping.name or str(target_mapping.id)
            table_name = target_table.display_name if target_table is not None else "unknown table"
            missing.append(f"{target_name} ({table_name})")
    return missing


def _latest_contribution_matches_identity(
    session: Session,
    *,
    target_mapping: TabularOntologyMapping,
    tenant_id: uuid.UUID | None,
) -> bool:
    """True when existing contributions use the target's identity columns.

    Cross-version identity-column equality is not enforced at approval
    time, so a version that changed identity columns would pass a bare
    existence check and then silently resolve zero targets (row keys
    hash the identity dict). Comparing the latest contribution's
    identity keys keeps the run failing closed with a clear message
    instead.
    """
    stmt = (
        select(EntityTabularContribution.identity_values)
        .join(Entity, col(Entity.id) == col(EntityTabularContribution.entity_id))
        .where(col(EntityTabularContribution.datatable_id) == target_mapping.datatable_id)
        .where(col(Entity.entity_type) == _mapping_entity_type(target_mapping))
        .order_by(col(EntityTabularContribution.updated_at).desc())
        .limit(1)
    )
    stmt = _tenant_filter(stmt, EntityTabularContribution, tenant_id)
    latest_identity = session.execute(stmt).scalar()
    if not isinstance(latest_identity, dict):
        return True
    configured = (target_mapping.mapping_config or {}).get("identity_columns")
    if not isinstance(configured, list) or not configured:
        return True
    return set(latest_identity.keys()) == {str(column) for column in configured}


def _prepare_relationship_target_resolvers(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    validation: MappingValidation,
    rows: RowSource,
    progress_callback: ProgressCallback | None = None,
    stage_timings_sec: dict[str, float] | None = None,
    preload_direct_targets: bool = True,
    run: TabularOntologyMaterializationRun | None = None,
    source_mapping: TabularOntologyMapping | None = None,
    source_datatable: DataTable | None = None,
    scratch: RunScratch | None = None,
    phase_checkpoint: Callable[[], None] | None = None,
) -> list[_ResolvedRelationshipMapping]:
    # Small direct dimensions are shared under one global memory budget.
    # Larger direct targets are loaded per write window during the row loop,
    # without another source pass. True join-table fanout is the only shape
    # that needs an ordered spill-backed prepass.
    resolved_by_index: dict[int, _ResolvedRelationshipMapping] = {}
    if not rows.count:
        return []

    join_states: list[tuple[int, dict[str, Any], TabularOntologyMapping]] = []
    bounded_target_cache: dict[uuid.UUID, dict[str, _EntityEndpointRef] | None] = {}
    bounded_identity_cache: dict[
        tuple[uuid.UUID, tuple[str, ...]], dict[tuple[Any, ...], _EntityEndpointRef]
    ] = {}
    direct_window_cache: dict[tuple[uuid.UUID, tuple[str, ...]], DirectTargetWindow] = {}
    target_type_cache: dict[uuid.UUID, dict[str, str]] = {}
    version_ids_cache: dict[uuid.UUID, list[uuid.UUID]] = {}
    remaining_preload_bytes = DIRECT_TARGET_PRELOAD_BYTE_BUDGET
    # Another project is matched only as far as the run's people may read it now.
    foreign_access = ForeignTargetAccessCache.for_run(
        session, source_mapping=source_mapping, run=run
    )
    unreadable: set[int] = set()
    identifier_windows: dict[WindowKey, IdentifierWindow] = {}
    for rel_index, rel in enumerate(validation.relationship_mappings):
        if identifier_target_namespace(rel) is not None:
            resolved_by_index[rel_index] = identifier_resolved_relationship(
                session,
                relationship=rel,
                project_id=project_id,
                tenant_id=tenant_id,
                foreign_access=foreign_access,
                windows=identifier_windows,
            )
            continue
        target_mapping = _lookup_target_mapping(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            rel=rel,
        )
        if target_mapping is None:
            continue
        # The target helpers read a target of another project on that project's Main.
        target_project_id = target_mapping.project_id
        access = foreign_access.get(target_project_id) if target_project_id != project_id else None
        readable_tuple_ids = access.tuple_ids if access is not None else None
        if access is not None and not access.readable:
            unreadable.add(rel_index)
            if rel.get("join_table_id"):
                join_states.append((rel_index, rel, target_mapping))
                continue
            resolved_by_index[rel_index] = withheld_relationship(rel, target_mapping)
            continue
        identity_types = target_type_cache.get(target_mapping.id)
        if identity_types is None:
            self_target = source_mapping is not None and target_mapping.id == source_mapping.id
            identity_types = target_column_types(
                session,
                target_mapping,
                check=rows.probe,
                current_source=self_target,
                source_transaction_id=(run.source_transaction_id if self_target and run else None),
            )
            target_type_cache[target_mapping.id] = identity_types
        if rel.get("join_table_id"):
            join_states.append((rel_index, rel, target_mapping))
            continue
        target_mapping_ids = version_ids_cache.get(target_mapping.id)
        if target_mapping_ids is None:
            target_mapping_ids = target_mapping_version_ids(session, target_mapping)
            version_ids_cache[target_mapping.id] = target_mapping_ids
        if preload_direct_targets and target_mapping.id not in bounded_target_cache:
            bounded_target_cache[target_mapping.id] = _load_bounded_relationship_target_entities(
                session,
                target_mapping=target_mapping,
                tenant_id=tenant_id,
                project_id=target_project_id,
                byte_budget=remaining_preload_bytes,
                target_mapping_ids=target_mapping_ids,
                readable_tuple_ids=readable_tuple_ids,
            )
            loaded_targets = bounded_target_cache[target_mapping.id]
            if loaded_targets is not None:
                remaining_preload_bytes = max(
                    0,
                    remaining_preload_bytes - _estimated_target_cache_bytes(loaded_targets),
                )
        bounded_targets = bounded_target_cache.get(target_mapping.id)
        if bounded_targets is not None:
            identity_cache_key = (
                target_mapping.id,
                tuple(str(column) for column in rel["target_identity_columns"]),
            )
            identity_index = bounded_identity_cache.get(identity_cache_key)
            if identity_index is None:
                identity_index = _bounded_target_identity_index(
                    session,
                    target_mapping=target_mapping,
                    target_entities_by_row_key=bounded_targets,
                    target_identity_columns=rel["target_identity_columns"],
                    tenant_id=tenant_id,
                    target_mapping_ids=target_mapping_ids,
                )
                bounded_identity_cache[identity_cache_key] = identity_index
            resolved_by_index[rel_index] = _ResolvedRelationshipMapping(
                relationship=rel,
                target_mapping=target_mapping,
                target_entities_by_row_key=bounded_targets,
                direct_target_entities_by_identity=identity_index,
                target_identity_types=identity_types,
                foreign_unresolved_reason=access.unresolved_reason if access else None,
            )
        else:
            identity_cache_key = (
                target_mapping.id,
                tuple(str(column) for column in rel["target_identity_columns"]),
            )
            target_window = direct_window_cache.get(identity_cache_key)
            if target_window is None:
                target_window = DirectTargetWindow(
                    session,
                    target_mapping=target_mapping,
                    tenant_id=tenant_id,
                    project_id=target_project_id,
                    target_identity_columns=rel["target_identity_columns"],
                    target_identity_types=identity_types,
                    target_mapping_ids=target_mapping_ids,
                    readable_tuple_ids=readable_tuple_ids,
                )
                direct_window_cache[identity_cache_key] = target_window
            resolved_by_index[rel_index] = _ResolvedRelationshipMapping(
                relationship=rel,
                target_mapping=target_mapping,
                target_entities_by_row_key={},
                direct_target_entities_by_identity=target_window,
                target_identity_types=identity_types,
                foreign_unresolved_reason=access.unresolved_reason if access else None,
            )

    join_store = None
    if join_states:
        relationships = {rel_index: rel for rel_index, rel, _ in join_states}
        join_store = open_prepared_join_target_store(
            session,
            run=run,
            source_mapping=source_mapping,
            source_datatable=source_datatable,
            target_mappings=[
                (rel_index, target_mapping) for rel_index, _rel, target_mapping in join_states
            ],
            relationships=relationships,
            rows=rows,
            scratch=scratch,
            phase_checkpoint=phase_checkpoint,
            project_id=project_id,
            tenant_id=tenant_id,
            progress_callback=progress_callback,
            stage_timings_sec=stage_timings_sec,
        )
    try:
        cursors_to_hydrate = []
        join_identity_types = []
        for rel_index, rel, target_mapping in join_states:
            if join_store is None:
                raise RuntimeError("join target store was not initialized")
            cursor = join_store.cursor(rel_index)
            foreign = target_mapping.project_id != project_id
            resolved_by_index[rel_index] = _ResolvedRelationshipMapping(
                relationship=rel,
                target_mapping=target_mapping,
                target_entities_by_row_key={},
                join_targets=cursor,
                foreign_unresolved_reason=(
                    foreign_access.get(target_mapping.project_id).unresolved_reason
                    if foreign
                    else None
                ),
            )
            if source_mapping is None and foreign:
                raise MappingValidationError("Foreign join targets require a source mapping")
            if rel_index in unreadable:
                # Matched against nothing: every join match stays unresolved.
                continue
            cursors_to_hydrate.append((cursor, target_mapping))
            join_column_types = target_column_types(
                session,
                source_mapping or target_mapping,
                datatable_id=uuid.UUID(str(rel["join_table_id"])),
                check=rows.probe,
            )
            join_identity_types.append(
                {
                    target: join_column_types.get(source, "")
                    for source, target in zip(
                        rel["join_target_columns"], rel["target_identity_columns"]
                    )
                }
            )
        hydrate_relationship_target_cursors(
            session,
            cursors=cursors_to_hydrate,
            source_identity_types=join_identity_types,
            target_identity_types_by_mapping=target_type_cache,
            tenant_id=tenant_id,
            project_id=project_id,
            progress_callback=progress_callback,
            stage_timings_sec=stage_timings_sec,
            readable_tuples_by_project=foreign_access.readable_tuples(),
        )
    except BaseException:
        if join_store is not None:
            join_store.close()
        raise

    return [resolved_by_index[rel_index] for rel_index in sorted(resolved_by_index)]
