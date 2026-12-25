"""Response schemas for the ontology relationship reads.

These exist so the row shape is GENERATED rather than described. Both
relationship handlers return bare dicts, so FastAPI emitted
``{"type": "object", "additionalProperties": true}`` into openapi.json,
the TypeScript generator could only produce ``Record<string, unknown>``,
and the App Workspace SDK reference had to restate the shape in prose
that drifts. App code then guesses at field names, and a wrong guess
fails SILENTLY: filtering on a key that does not exist yields an empty
list, which reads as "this entity has no such relationship" rather than
"wrong field name".

They live in their own module, beside the ``operations_schemas`` precedent,
rather than above the handlers, because 137 lines of models in a route file
move every route's line number and re-churn the ``api_surface_inventory``
pins on each docstring edit. It also gives the row shape one home:
``_serialize_relationship`` feeds the relationship reads and writes, the
entity detail read, and the relationship batch read, which all import these.

WHY NOT ``response_model=``, given these models declare every key the
serializers emit: with ``response_model`` FastAPI would construct the
model and serialise THAT, so every optional field absent from a row today
would materialise as an explicit ``null``. Code discriminating with
``"entity_id" in row`` -- which is exactly how a caller detects the
conditional far-endpoint projection below -- would silently start seeing
the key on every row. And any future type drift would become a 500 in
production instead of a passing response. ``responses={200: ...}`` puts
the schema in OpenAPI and leaves serialisation alone.

The two list reads use ``responses={200: ...}``; the other routes use
``backend.api.response_docs.documented``, which also leaves the runtime
field a plain dict. ``test_relationship_response_schemas`` and the test
client's documented-response check (backend/tests/support/
response_contracts.py) keep these honest against the serializers.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import Field

from backend.api.response_docs import OpenResponse, documented


class RelationshipEndpointBrief(OpenResponse):
    """One end of a relationship, as carried inline on entity reads."""

    id: uuid.UUID
    # Never null: _entity_name falls back to the canonical name or a
    # policy-visible label. The BRIEF is nullable, the name inside is not.
    name: str
    entity_type: str


class RelationshipSource(OpenResponse):
    """Where the relationship came from."""

    asset_kind: str | None = None
    asset_id: uuid.UUID | None = None
    materialization_id: uuid.UUID | None = None
    locator: dict[str, Any] | None = None


class RelationshipLineage(OpenResponse):
    projection_run_id: uuid.UUID | None = None
    projector_id: str | None = None
    write_scope: str | None = None


class RelationshipLocators(OpenResponse):
    source: dict[str, Any] | None = None
    output: dict[str, Any] | None = None
    evidence: list[dict[str, Any]] = Field(default_factory=list)


class RelationshipFreshness(OpenResponse):
    status: str = Field(description='"fresh", "stale", or "unbacked".')
    source_kind: str | None = None
    last_updated_at: str | None = None
    active_evidence_count: int = 0
    stale_evidence_count: int = 0


class RelationshipEvidenceSource(OpenResponse):
    asset_kind: str | None = None
    asset_id: uuid.UUID | None = None
    materialization_id: uuid.UUID | None = None
    locator: dict[str, Any] | None = None


class RelationshipEvidenceItem(OpenResponse):
    id: uuid.UUID
    source: RelationshipEvidenceSource
    evidence_locator: dict[str, Any] | None = None
    evidence_summary: str | None = None
    output_locator: dict[str, Any] | None = None
    projector_id: str | None = None
    write_scope: str | None = None
    confidence: float | None = None
    review_status: str | None = None
    status: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class RelationshipProposal(OpenResponse):
    id: uuid.UUID
    fact_kind: str | None = None
    status: str | None = None
    title: str | None = None
    confidence: float | None = None
    relationship_id: uuid.UUID | None = None
    property_name: str | None = None
    decided_at: str | None = None
    superseded_by_id: uuid.UUID | None = None
    created_at: str | None = None


class RelationshipReview(OpenResponse):
    status: str | None = None
    proposal_count: int = 0
    statuses: list[str] = Field(default_factory=list)
    proposals: list[RelationshipProposal] = Field(default_factory=list)


class RelationshipRow(OpenResponse):
    """A row from ``GET /ontology/relationships``.

    Deliberately leaner than :class:`EntityRelationshipRow`: this read has
    no queried entity to orient against and does not join the endpoints,
    so there are no endpoint briefs and no valid interval. Resolve names
    and types with ``getEntity`` on the two ids, or use the per-entity
    read, which carries them.
    """

    id: uuid.UUID
    from_entity_id: uuid.UUID = Field(description="Canonical source entity id.")
    to_entity_id: uuid.UUID = Field(description="Canonical target entity id.")
    relationship_type: str | None = Field(
        default=None,
        description="Relationship kind.",
    )
    properties: dict[str, Any] = Field(
        default_factory=dict, description="Caller-defined; deliberately untyped."
    )


class RelationshipRecord(RelationshipRow):
    """One relationship with its valid interval, endpoints, and evidence.

    ``create_relationship``, ``get_relationship`` and
    ``update_relationship_valid_interval`` return this; the per-entity read
    adds the far-endpoint projection (:class:`EntityRelationshipRow`).
    """

    valid_from: datetime | None = None
    valid_to: datetime | None = Field(default=None, description="null means still valid.")
    from_entity: RelationshipEndpointBrief | None = Field(
        default=None, description="null when that endpoint is unreadable."
    )
    to_entity: RelationshipEndpointBrief | None = Field(
        default=None, description="null when that endpoint is unreadable."
    )

    raw_from_entity_id: uuid.UUID | None = Field(
        default=None,
        description="Pre-merge source id, present only when it differs from canonical.",
    )
    raw_to_entity_id: uuid.UUID | None = Field(
        default=None,
        description="Pre-merge target id, present only when it differs from canonical.",
    )

    # Shared metadata block, one fixed key set from
    # backend/modules/ontology/read_models/metadata.py::shared_metadata.
    confidence: float | None = None
    review_status: str | None = None
    source_kind: str | None = None
    evidence_count: int = 0
    freshness: RelationshipFreshness | None = None
    source: RelationshipSource | None = None
    lineage: RelationshipLineage | None = None
    locators: RelationshipLocators | None = None
    evidence: list[RelationshipEvidenceItem] = Field(default_factory=list)
    review: RelationshipReview | None = None


class EntityRelationshipRow(RelationshipRecord):
    """A row from ``GET /ontology/entities/{entity_id}/relationships``.

    A strict superset of :class:`RelationshipRecord`.
    """

    # The far-endpoint projection. Optional in the schema because it is
    # genuinely conditional at runtime -- see the field descriptions.
    direction: str | None = Field(
        default=None,
        description=(
            '"outgoing" or "incoming", relative to the entity you queried '
            "(after merge resolution). Conditional, exactly as entity_id below."
        ),
    )
    entity_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "Convenience projection of the OTHER endpoint. CONDITIONAL: it is "
            "emitted only when the far endpoint entity could be loaded. A row "
            "whose far endpoint is deleted or otherwise unreadable carries no "
            "entity_id / entity_type / entity_name / direction at all, and "
            "from_entity / to_entity are null on that side too. "
            "Merges are NOT a cause: a merged-away id you were handed resolves "
            "to its canonical entity before the endpoints are compared, so the "
            "projection survives a merge (verified by "
            "test_merged_endpoint_row_reports_the_canonical_projection). "
            "Do not identify the far end by comparing your id against "
            "from_entity_id / to_entity_id: those are CANONICAL ids, so a "
            "merged-away id matches neither. Use this field when present, and "
            "otherwise match on the briefs: "
            "[row.from_entity, row.to_entity].find(e => e?.entity_type === 'team')."
        ),
    )
    entity_name: str | None = Field(
        default=None,
        description="Name of the OTHER endpoint. Conditional, exactly as entity_id.",
    )
    entity_type: str | None = Field(
        default=None,
        description=(
            "Type of the OTHER endpoint. Conditional, exactly as entity_id. "
            "Filtering a relationship list on this field yields nothing on rows "
            "where it is absent, which is indistinguishable from the entity "
            "having no such relationship -- prefer the brief-matching recipe on "
            "entity_id when you need every row."
        ),
    )
    entity_project_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "Project that owns the OTHER endpoint. It differs from the queried "
            "project on a cross-project link. Conditional, exactly as entity_id."
        ),
    )


class RelationshipProjection(OpenResponse):
    """Where the relationship was projected from, flattened for the detail read."""

    projection_run_id: uuid.UUID | None = None
    projector_id: str | None = None
    write_scope: str | None = None
    source_asset_kind: str | None = None
    source_asset_id: uuid.UUID | None = None
    source_locator: dict[str, Any] | None = None
    output_locator: dict[str, Any] | None = None
    confidence: float | None = None
    review_status: str | None = None
    freshness: RelationshipFreshness | None = None


class RelationshipReviewSummary(OpenResponse):
    proposal_count: int = 0
    statuses: list[str] = Field(default_factory=list)


class RelationshipDetail(RelationshipRecord):
    """``GET /ontology/relationships/{relationship_id}``: the record plus review detail."""

    projection: RelationshipProjection
    contributions: list[RelationshipEvidenceItem] = Field(description="The same items as evidence.")
    proposals: list[RelationshipProposal] = Field(
        description="The same items as review.proposals (newest 25)."
    )
    review_summary: RelationshipReviewSummary


# Response field for the routes that return one RelationshipRecord.
RECORD_RESPONSE = documented(RelationshipRecord)


class RelationshipWindow(OpenResponse):
    """Mirrors ``RelationshipReadModelWindow.meta()``."""

    limit: int
    returned: int
    has_more: bool
    total: int


class EntityRelationshipsResponse(OpenResponse):
    entity_id: uuid.UUID
    requested_id: uuid.UUID | None = None
    redirect: bool = False
    valid_at: datetime | None = None
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    relationships: list[EntityRelationshipRow]
    relationships_window: RelationshipWindow


__all__ = [
    "RECORD_RESPONSE",
    "EntityRelationshipRow",
    "EntityRelationshipsResponse",
    "RelationshipDetail",
    "RelationshipProjection",
    "RelationshipRecord",
    "RelationshipEndpointBrief",
    "RelationshipEvidenceItem",
    "RelationshipEvidenceSource",
    "RelationshipFreshness",
    "RelationshipLineage",
    "RelationshipLocators",
    "RelationshipProposal",
    "RelationshipReview",
    "RelationshipReviewSummary",
    "RelationshipRow",
    "RelationshipSource",
    "RelationshipWindow",
]
