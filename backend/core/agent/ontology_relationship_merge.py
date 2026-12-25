"""Exact duplicate relationship merge support for the ontology correction tool."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlmodel import Session, col, select

from backend.core.agent.agent_disclosure import agent_hidden_ids
from backend.core.ontology.registry.repointing import (
    repoint_relationship_dependents,
)
from backend.models.knowledge.entities import EntityRelationship
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.operations.object_state import (
    delete_branch_relationship,
    ensure_branch_relationship,
)

RelationshipMergeSpec = tuple[uuid.UUID, uuid.UUID, str]


def relationship_merge_schema(evidence_schema: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "array",
        "items": {
            "type": "object",
            "required": [
                "keeper_relationship_id",
                "victim_relationship_id",
                "evidence",
            ],
            "properties": {
                "keeper_relationship_id": {"type": "string"},
                "victim_relationship_id": {"type": "string"},
                "evidence": evidence_schema,
            },
        },
    }


def parse_relationship_merge_specs(
    items: list[Any],
    *,
    parse_uuid: Callable[[Any, str], uuid.UUID],
    parse_evidence: Callable[[dict[str, Any], str], str],
) -> tuple[list[RelationshipMergeSpec], set[uuid.UUID]]:
    specs: list[RelationshipMergeSpec] = []
    relationship_ids: set[uuid.UUID] = set()
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"relationship_merges[{index}] must be an object")
        keeper_id = parse_uuid(
            item.get("keeper_relationship_id"),
            f"relationship_merges[{index}].keeper_relationship_id",
        )
        victim_id = parse_uuid(
            item.get("victim_relationship_id"),
            f"relationship_merges[{index}].victim_relationship_id",
        )
        if keeper_id == victim_id:
            raise ValueError("relationship merge requires two different relationships")
        evidence = parse_evidence(item, f"relationship_merges[{index}]")
        specs.append((keeper_id, victim_id, evidence))
        relationship_ids.update((keeper_id, victim_id))
    keeper_ids = {keeper_id for keeper_id, _, _ in specs}
    victim_ids = [victim_id for _, victim_id, _ in specs]
    if len(victim_ids) != len(set(victim_ids)):
        raise ValueError("a victim relationship may be merged only once per call")
    if keeper_ids.intersection(victim_ids):
        raise ValueError("a relationship cannot be both keeper and victim in one call")
    return specs, relationship_ids


def resolve_relationship_merges(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    specs: list[RelationshipMergeSpec],
    relationship_ids: set[uuid.UUID],
) -> list[tuple[EntityRelationship, EntityRelationship, str]]:
    statement = (
        select(EntityRelationship)
        .where(col(EntityRelationship.id).in_(relationship_ids))
        .where(col(EntityRelationship.project_id) == project_id)
    )
    statement = (
        statement.where(col(EntityRelationship.tenant_id).is_(None))
        if tenant_id is None
        else statement.where(col(EntityRelationship.tenant_id) == tenant_id)
    )
    relationships = {
        relationship.id: relationship for relationship in session.scalars(statement).all()
    }
    # A relationship withheld from agents is merged as if it did not exist.
    for withheld_id in agent_hidden_ids(
        session, project_id, AssetKind.RELATIONSHIP, list(relationships)
    ):
        relationships.pop(withheld_id)
    resolved: list[tuple[EntityRelationship, EntityRelationship, str]] = []
    for keeper_id, victim_id, evidence in specs:
        keeper = relationships.get(keeper_id)
        victim = relationships.get(victim_id)
        if keeper is None or victim is None:
            raise ValueError(
                "relationship merge ids must identify live relationships in this project"
            )
        keeper_key = (
            keeper.from_entity_id,
            keeper.to_entity_id,
            keeper.relationship_type,
            keeper.project_branch_id,
        )
        victim_key = (
            victim.from_entity_id,
            victim.to_entity_id,
            victim.relationship_type,
            victim.project_branch_id,
        )
        if keeper_key != victim_key:
            raise ValueError(
                "relationship merge requires exact duplicate endpoints, type, and test scope"
            )
        resolved.append((keeper, victim, evidence))
    return resolved


def merge_duplicate_relationship(
    session: Session,
    *,
    keeper: EntityRelationship,
    victim: EntityRelationship,
    evidence: str,
) -> dict[str, str]:
    # Both rows are Main-owned when a branch merges an inherited duplicate.
    # The keeper has to become a branch working copy before its properties
    # move, and the victim must be tombstoned for this branch only -- a plain
    # session.delete would destroy a relationship every other branch and Main
    # still depend on. The endpoint/scope equality check in
    # resolve_relationship_merges already ran against the pre-fork rows.
    keeper = ensure_branch_relationship(session, keeper)
    keeper_properties = dict(keeper.properties or {})
    merged_values = dict(keeper_properties.get("merged_property_values") or {})
    for key, value in (victim.properties or {}).items():
        if key not in keeper_properties:
            keeper_properties[key] = value
            continue
        if keeper_properties[key] == value:
            continue
        values = list(merged_values.get(key) or [])
        for candidate in (keeper_properties[key], value):
            if candidate not in values:
                values.append(candidate)
        merged_values[key] = values
    if merged_values:
        keeper_properties["merged_property_values"] = merged_values

    merged_ids = list(keeper_properties.get("merged_relationship_ids") or [])
    if str(victim.id) not in merged_ids:
        merged_ids.append(str(victim.id))
    keeper_properties["merged_relationship_ids"] = merged_ids

    merge_evidence = list(keeper_properties.get("relationship_merge_evidence") or [])
    if evidence not in merge_evidence:
        merge_evidence.append(evidence)
    keeper_properties["relationship_merge_evidence"] = merge_evidence

    merged_sources = list(keeper_properties.get("relationship_merge_sources") or [])
    for relationship in (keeper, victim):
        source = {
            "source_asset_kind": relationship.source_asset_kind,
            "source_asset_id": (
                str(relationship.source_asset_id) if relationship.source_asset_id else None
            ),
            "source_materialization_id": (
                str(relationship.source_materialization_id)
                if relationship.source_materialization_id
                else None
            ),
            "source_locator": relationship.source_locator,
            "projector_id": relationship.projector_id,
            "write_scope": relationship.write_scope,
            "confidence": relationship.confidence,
            "review_status": relationship.review_status,
        }
        if source not in merged_sources:
            merged_sources.append(source)
    keeper_properties["relationship_merge_sources"] = merged_sources

    keeper.properties = keeper_properties
    session.add(keeper)
    repoint_relationship_dependents(
        session,
        from_relationship_id=victim.id,
        to_relationship_id=keeper.id,
    )
    victim_id = victim.id
    delete_branch_relationship(session, victim)
    return {
        "keeper_relationship_id": str(keeper.id),
        "retired_relationship_id": str(victim_id),
    }


__all__ = [
    "merge_duplicate_relationship",
    "parse_relationship_merge_specs",
    "relationship_merge_schema",
    "resolve_relationship_merges",
]
