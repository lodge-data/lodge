"""Branch copy-on-write preparation for ontology correction batches."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.operations.object_state import ensure_branch_entity

ProfileCorrection = tuple[Entity, str, Any, str]
RelationshipCorrection = tuple[Entity, Entity, str, dict[str, Any], str]
MergeCorrection = tuple[Entity, Entity, str]


def prepare_writable_entities(
    session: Session,
    profiles: list[ProfileCorrection],
    relationships: list[RelationshipCorrection],
    merges: list[MergeCorrection],
) -> tuple[
    list[ProfileCorrection],
    list[RelationshipCorrection],
    list[MergeCorrection],
]:
    """Fork inherited entities once and replace every correction endpoint."""

    working_entities: dict[uuid.UUID, Entity] = {}

    def writable(entity: Entity) -> Entity:
        working = working_entities.get(entity.id)
        if working is None:
            working = ensure_branch_entity(session, entity)
            working_entities[entity.id] = working
        return working

    return (
        [
            (writable(entity), property_name, value, evidence)
            for entity, property_name, value, evidence in profiles
        ],
        [
            (
                writable(source),
                writable(target),
                relationship_type,
                properties,
                evidence,
            )
            for source, target, relationship_type, properties, evidence in relationships
        ],
        [(writable(keeper), writable(victim), evidence) for keeper, victim, evidence in merges],
    )
