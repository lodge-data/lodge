"""Generic structural overlap detection for ontology relationship and operation types.

Shared by both authoring-time agent guards and project-branch merge checks so
both layers use one definition of structural overlap with no hardcoded domain
terms.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.relationship_type_definitions import (
    ENTITY_TYPE_WILDCARD,
    RelationshipTypeDefinition,
)
from backend.modules.project_branches.copy_on_write import branch_kind_scope_clause

OverlapScope = Literal["active", "main"]


@dataclass(frozen=True)
class OperationFootprint:
    """The concrete graph writes declared by an operation type's ``effect_schema``."""

    created_entity_types: frozenset[str] = frozenset()
    written_relationship_types: frozenset[str] = frozenset()
    updated_properties: frozenset[str] = frozenset()

    @property
    def is_empty(self) -> bool:
        return not (
            self.created_entity_types
            or self.written_relationship_types
            or self.updated_properties
        )


def _norm_type(value: Any) -> str:
    return str(value or "").strip().lower()


def operation_write_footprint(effect_schema: Mapping[str, Any] | None) -> OperationFootprint:
    """Extract the entity types, relationship types, and properties written by an effect schema."""

    if not isinstance(effect_schema, Mapping):
        return OperationFootprint()
    effects = effect_schema.get("effects")
    if not isinstance(effects, list):
        return OperationFootprint()

    created_entities: set[str] = set()
    written_rels: set[str] = set()
    updated_props: set[str] = set()

    for effect in effects:
        if not isinstance(effect, Mapping):
            continue
        kind = str(effect.get("kind") or "").strip()
        if kind in {"create_entity", "upsert_related_entities"}:
            entity_type = _norm_type(effect.get("entity_type"))
            if entity_type:
                created_entities.add(entity_type)
        if kind in {
            "create_relationship",
            "update_relationship",
            "delete_relationship",
            "upsert_related_entities",
        }:
            rel_type = _norm_type(effect.get("relationship_type"))
            if rel_type:
                written_rels.add(rel_type)
        if kind == "upsert_related_entities":
            item_links = effect.get("item_links")
            if isinstance(item_links, list):
                for link in item_links:
                    if isinstance(link, Mapping):
                        rel_type = _norm_type(link.get("relationship_type"))
                        if rel_type:
                            written_rels.add(rel_type)
        if kind == "update_target_properties":
            props = effect.get("properties")
            if isinstance(props, Mapping):
                updated_props.update(_norm_type(k) for k in props if str(k).strip())
        if kind == "adjust_target_numeric_properties":
            adjustments = effect.get("adjustments")
            if isinstance(adjustments, Mapping):
                updated_props.update(_norm_type(k) for k in adjustments if str(k).strip())

    return OperationFootprint(
        created_entity_types=frozenset(created_entities),
        written_relationship_types=frozenset(written_rels),
        updated_properties=frozenset(updated_props),
    )


def operation_footprint_overlap(
    candidate: OperationFootprint, existing: OperationFootprint
) -> dict[str, list[str]] | None:
    """Return the shared write elements between two operations on the same target type, or None.

    Two operations on the same target entity type overlap structurally when:
    - both create at least one of the same entity types, OR
    - both write at least one of the same relationship types, OR
    - neither creates entities/relationships and both mutate the exact same non-empty
      set of target properties.
    """

    shared_entities = sorted(candidate.created_entity_types & existing.created_entity_types)
    shared_rels = sorted(candidate.written_relationship_types & existing.written_relationship_types)
    if shared_entities or shared_rels:
        overlap: dict[str, list[str]] = {}
        if shared_entities:
            overlap["shared_created_entity_types"] = shared_entities
        if shared_rels:
            overlap["shared_relationship_types"] = shared_rels
        return overlap
    if (
        not candidate.created_entity_types
        and not existing.created_entity_types
        and not candidate.written_relationship_types
        and not existing.written_relationship_types
        and candidate.updated_properties
        and candidate.updated_properties == existing.updated_properties
    ):
        return {"shared_updated_properties": sorted(candidate.updated_properties)}
    return None


def overlapping_relationship_types(
    session: Session,
    *,
    project_id: uuid.UUID,
    from_entity_type: str,
    to_entity_type: str,
    exclude_id: uuid.UUID | None = None,
    exclude_name: str | None = None,
    scope: OverlapScope = "active",
) -> list[dict[str, Any]]:
    """Active relationship types in ``project_id`` sharing ``(from_entity_type, to_entity_type)``.

    Matches across both local and cross-project endpoints of the same type name so a
    local edge cannot silently shadow an existing cross-project edge.
    """

    from_norm = _norm_type(from_entity_type)
    to_norm = _norm_type(to_entity_type)
    if not from_norm or not to_norm or ENTITY_TYPE_WILDCARD in (from_norm, to_norm):
        return []

    stmt = select(RelationshipTypeDefinition).where(
        RelationshipTypeDefinition.project_id == project_id,
        col(RelationshipTypeDefinition.deprecated_at).is_(None),
        RelationshipTypeDefinition.from_entity_type == from_norm,
        RelationshipTypeDefinition.to_entity_type == to_norm,
    )
    if scope == "main":
        stmt = stmt.where(main_owned_clause(RelationshipTypeDefinition)).execution_options(
            include_all_project_branches=True
        )
    else:
        stmt = stmt.where(
            branch_kind_scope_clause(RelationshipTypeDefinition, resource_kind="relationship_type")
        )

    rows = session.exec(stmt.order_by(RelationshipTypeDefinition.name)).all()
    excluded_name = _norm_type(exclude_name) if exclude_name else None
    matches: list[dict[str, Any]] = []
    for row in rows:
        if exclude_id is not None and row.id == exclude_id:
            continue
        if excluded_name is not None and _norm_type(row.name) == excluded_name:
            continue
        matches.append(
            {
                "id": str(row.id),
                "name": row.name,
                "display_name": row.display_name,
                "description": row.description,
                "from_entity_type": row.from_entity_type,
                "to_entity_type": row.to_entity_type,
                "cross_project": bool(row.from_type_project_id or row.to_type_project_id),
            }
        )
    return matches


def overlapping_operation_types(
    session: Session,
    *,
    project_id: uuid.UUID,
    target_entity_type: str,
    effect_schema: Mapping[str, Any] | None,
    exclude_id: uuid.UUID | None = None,
    exclude_name: str | None = None,
    scope: OverlapScope = "active",
) -> list[dict[str, Any]]:
    """Active operation types on ``target_entity_type`` with overlapping graph writes."""

    target_norm = _norm_type(target_entity_type)
    candidate_fp = operation_write_footprint(effect_schema)
    if not target_norm or candidate_fp.is_empty:
        return []

    stmt = select(OntologyOperationTypeDefinition).where(
        OntologyOperationTypeDefinition.project_id == project_id,
        OntologyOperationTypeDefinition.target_entity_type == target_norm,
        OntologyOperationTypeDefinition.status == "active",
    )
    if scope == "main":
        stmt = stmt.where(main_owned_clause(OntologyOperationTypeDefinition)).execution_options(
            include_all_project_branches=True
        )
    else:
        stmt = stmt.where(
            branch_kind_scope_clause(
                OntologyOperationTypeDefinition, resource_kind="ontology_operation"
            )
        )

    rows = session.exec(stmt.order_by(OntologyOperationTypeDefinition.name)).all()
    excluded_name = _norm_type(exclude_name) if exclude_name else None
    matches: list[dict[str, Any]] = []
    for row in rows:
        if exclude_id is not None and row.id == exclude_id:
            continue
        if excluded_name is not None and _norm_type(row.name) == excluded_name:
            continue
        overlap = operation_footprint_overlap(
            candidate_fp, operation_write_footprint(row.effect_schema)
        )
        if overlap is None:
            continue
        matches.append(
            {
                "id": str(row.id),
                "name": row.name,
                "display_name": row.display_name,
                "description": row.description,
                "target_entity_type": row.target_entity_type,
                **overlap,
            }
        )
    return matches


__all__ = [
    "OperationFootprint",
    "operation_footprint_overlap",
    "operation_write_footprint",
    "overlapping_operation_types",
    "overlapping_relationship_types",
]
