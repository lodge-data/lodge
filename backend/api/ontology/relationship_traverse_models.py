"""Request and response contracts of the relationship traversal read."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from backend.api.ontology.relationship_schemas import EntityRelationshipRow
from backend.api.response_docs import OpenResponse

MAX_TRAVERSE_START_ENTITIES = 200
MAX_TRAVERSE_RELATIONSHIP_TYPES = 32
MAX_TRAVERSE_ENTITY_TYPES = 32
MAX_TRAVERSE_DEPTH = 8
#: The most edges one traversal returns, whatever the request asks for.
MAX_TRAVERSE_EDGES = 5_000


def _unique_names(values: list[str]) -> list[str]:
    cleaned = [value.strip() for value in values]
    if any(not value or len(value) > 200 for value in cleaned):
        raise ValueError("Names must contain 1 to 200 characters.")
    return sorted(set(cleaned))


class RelationshipTraverseRequest(BaseModel):
    start_entity_ids: list[uuid.UUID] = Field(
        min_length=1,
        max_length=MAX_TRAVERSE_START_ENTITIES,
        description=(
            "Entities the walk starts from (depth 0). Ids the caller cannot read are ignored."
        ),
    )
    relationship_types: list[str] = Field(
        min_length=1,
        max_length=MAX_TRAVERSE_RELATIONSHIP_TYPES,
        description="Allowlist: only relationships of these types are walked and returned.",
    )
    direction: Literal["out", "in", "both"] = Field(
        default="out",
        description=(
            '"out" follows relationships from their source to their target, "in" follows '
            'them from target to source, "both" follows either.'
        ),
    )
    max_depth: int = Field(
        default=3, ge=1, le=MAX_TRAVERSE_DEPTH, description="Hops from the start entities."
    )
    max_edges: int = Field(
        default=1_000,
        ge=1,
        le=MAX_TRAVERSE_EDGES,
        description="Most edges to return. Reaching it sets truncated.",
    )
    entity_types: list[str] | None = Field(
        default=None,
        max_length=MAX_TRAVERSE_ENTITY_TYPES,
        description=(
            "When set, every entity on the walk, the start entities included, must be of one "
            "of these types, and an edge is returned only when both its ends are."
        ),
    )
    include_entities: bool = Field(
        default=True, description="Return the id, type and name of every entity reached."
    )
    view: Literal["full", "summary"] = Field(
        default="summary",
        description='"summary" omits edge properties and evidence, as in the relationship batch.',
    )
    valid_at: datetime | None = None
    valid_from: datetime | None = None
    valid_to: datetime | None = None

    @field_validator("relationship_types", "entity_types")
    @classmethod
    def names_are_unique_and_bounded(cls, values: list[str] | None) -> list[str] | None:
        return None if values is None else _unique_names(values)


class TraversedRelationshipRow(EntityRelationshipRow):
    """A relationship found by the walk; ``view="full"`` adds the batch's full row keys."""

    depth: int = 0


class TraversedEntity(OpenResponse):
    id: uuid.UUID
    entity_type: str | None
    canonical_name: str | None
    depth: int = 0


class RelationshipTraversal(OpenResponse):
    start_entity_ids: list[uuid.UUID] = Field(
        description="The requested start entities the caller may read, in request order."
    )
    edges: list[TraversedRelationshipRow] = Field(
        description="Each relationship once, in the order the walk found it (depth, then recency)."
    )
    entities: list[TraversedEntity] = Field(
        description="Every entity reached, start entities first; empty unless include_entities."
    )
    depth_reached: int = Field(description="Deepest hop that returned an edge; 0 when none.")
    truncated: bool = Field(description="True when a bound stopped the walk with more to read.")
    truncated_reason: Literal["max_edges", "max_depth"] | None = Field(
        default=None,
        description=(
            '"max_edges" when the edge cap cut the walk short, "max_depth" when edges remain '
            "beyond the last hop."
        ),
    )


__all__ = [
    "MAX_TRAVERSE_DEPTH",
    "MAX_TRAVERSE_EDGES",
    "RelationshipTraversal",
    "RelationshipTraverseRequest",
    "TraversedEntity",
    "TraversedRelationshipRow",
]
