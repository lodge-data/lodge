"""Mapping-owned edges from observation rows to the entities their columns name.

A mapping materializes edges only when a new identity appears, so an edge whose
target did not exist yet, or whose column is filled in on a later row (a work
order assigned to a machine after release), would be lost. Relationship
bindings are therefore asserted on every batch after the batch's entities
exist, through the registry's relationship write, with a projection run as
provenance. Repeating an assertion changes nothing; a target that does not
exist yet is counted and retried when a later row names it.
"""

from __future__ import annotations

import uuid
from typing import Any, Sequence

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_MANY,
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.relationship_types.crud import create_relationship_type
from backend.modules.ontology.tabular_mapping.observation_bindings import (
    RelationshipObservationBinding,
)


def apply_relationship_bindings(
    session: Session,
    *,
    project: Project,
    datatable: DataTable,
    mapping: TabularOntologyMapping,
    bindings: Sequence[RelationshipObservationBinding],
    rows: list[dict[str, Any]],
    entities: list[Entity],
) -> tuple[int, int]:
    """Assert every binding's edges for ``rows``; ``(asserted, unresolved)``."""

    asserted = unresolved = 0
    own_type = str((mapping.mapping_config or {}).get("entity_type") or "")
    for binding in bindings:
        pairs = _pairs(rows, entities, binding.column)
        if not pairs:
            continue
        targets = _resolve_targets(
            session, project.id, binding.target_entity_types, sorted({key for _, key in pairs})
        )
        resolved: dict[tuple[uuid.UUID, uuid.UUID], tuple[Entity, Entity]] = {}
        for source, key in pairs:
            target = targets.get(key)
            if target is None:
                unresolved += 1
            elif target.id != source.id:
                resolved[(source.id, target.id)] = (source, target)
        if not resolved:
            continue
        _ensure_type(session, project, binding, own_type, binding.target_entity_types[0])
        known = _existing_edges(session, binding.relationship_type, list(resolved.values()))
        missing = [pair for ids, pair in resolved.items() if ids not in known]
        if missing:
            _assert(session, project, datatable, mapping, binding, missing)
            asserted += len(missing)
    return asserted, unresolved


def _pairs(
    rows: list[dict[str, Any]], entities: list[Entity], column: str
) -> list[tuple[Entity, str]]:
    seen: dict[tuple[uuid.UUID, str], Entity] = {}
    for row, entity in zip(rows, entities):
        value = row.get(column)
        if value is None or (isinstance(value, float) and value != value):
            continue
        text = str(value).strip()
        if text:
            seen[(entity.id, text)] = entity
    return [(entity, key) for (_, key), entity in seen.items()]


def _resolve_targets(
    session: Session, project_id: uuid.UUID, entity_types: Sequence[str], keys: list[str]
) -> dict[str, Entity]:
    """Each key resolved in the first entity type that holds it, in the order given."""

    from backend.modules.ontology.observations.mapping_bindings import find_entities_for_rows

    found: dict[str, Entity] = {}
    for entity_type in entity_types:
        for table, mapping in _observation_mappings(session, project_id, entity_type):
            identity = (mapping.mapping_config or {}).get("identity_columns") or []
            pending = [key for key in keys if key not in found]
            if len(identity) != 1 or not pending:
                continue
            matches = find_entities_for_rows(
                session,
                mapping=mapping,
                datatable=table,
                config=dict(mapping.mapping_config or {}),
                rows=[{identity[0]: key} for key in pending],
            )
            found.update(
                {key: entity for key, entity in zip(pending, matches) if entity is not None}
            )
    return found


def _observation_mappings(
    session: Session, project_id: uuid.UUID, entity_type: str
) -> list[tuple[DataTable, TabularOntologyMapping]]:
    rows = session.exec(
        select(DataTable, TabularOntologyMapping)
        .join(TabularOntologyMapping, col(TabularOntologyMapping.datatable_id) == DataTable.id)
        .where(col(TabularOntologyMapping.project_id) == project_id)
        .where(col(TabularOntologyMapping.status) == "active")
        .where(TabularOntologyMapping.mapping_config["entity_type"].astext == entity_type)  # type: ignore[index]
        .where(col(DataTable.archived_at).is_(None))
        .order_by(col(DataTable.created_at), col(DataTable.id))
    ).all()
    return [(table, mapping) for table, mapping in rows]


def _ensure_type(
    session: Session,
    project: Project,
    binding: RelationshipObservationBinding,
    from_type: str,
    to_type: str,
) -> None:
    exists = session.exec(
        select(RelationshipTypeDefinition.id)
        .where(col(RelationshipTypeDefinition.project_id) == project.id)
        .where(col(RelationshipTypeDefinition.name) == binding.relationship_type)
        .where(col(RelationshipTypeDefinition.deprecated_at).is_(None))
    ).first()
    if exists is not None:
        return
    create_relationship_type(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=binding.relationship_type,
        display_name=binding.display_name
        or binding.relationship_type.replace("_", " ").title(),
        from_entity_type=from_type,
        to_entity_type=to_type,
        cardinality=CARDINALITY_MANY_TO_MANY,
    )


def _existing_edges(
    session: Session, relationship_type: str, pairs: list[tuple[Entity, Entity]]
) -> set[tuple[uuid.UUID, uuid.UUID]]:
    rows: Any = session.exec(
        select(EntityRelationship.from_entity_id, EntityRelationship.to_entity_id)
        .where(col(EntityRelationship.relationship_type) == relationship_type)
        .where(col(EntityRelationship.from_entity_id).in_({a.id for a, _ in pairs}))
        .where(col(EntityRelationship.to_entity_id).in_({b.id for _, b in pairs}))
        .where(branch_scope_clause(EntityRelationship))
    ).all()
    return {(row[0], row[1]) for row in rows}


def _assert(
    session: Session,
    project: Project,
    datatable: DataTable,
    mapping: TabularOntologyMapping,
    binding: RelationshipObservationBinding,
    missing: list[tuple[Entity, Entity]],
) -> None:
    run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=datatable.id,
        trigger_kind="observation_relationship_binding",
        projector_id=f"observation_mapping:{mapping.id}",
        write_scope=f"observation_mapping:{mapping.id}:{binding.relationship_type}",
        metadata={"relationship_type": binding.relationship_type, "column": binding.column},
    )
    for from_entity, to_entity in missing:
        create_relationship(
            session,
            project.id,
            from_entity.id,
            to_entity.id,
            binding.relationship_type,
            projection_envelope=envelope,
        )
    complete_projection_run(session, run, metadata={"asserted": len(missing)})


__all__ = ["apply_relationship_bindings"]
