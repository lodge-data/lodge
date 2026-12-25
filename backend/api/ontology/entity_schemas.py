"""Response schemas for the entity reads.

``list_entities``, ``query_entities`` and ``get_entities_batch`` all render
rows with ``hydrate_entity_rows`` (backend/api/ontology/entity_hydration.py),
whose key set depends on ``view`` and ``fields``; :class:`EntityRow` declares
the identity keys every row carries as required and the view-dependent keys
as optional. ``get_entity`` adds detail blocks on top of ``render_entity``.
Documented, not enforced: see ``backend/api/response_docs.py``;
``test_entity_response_schemas`` checks the fields against real responses.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from backend.api.ontology.entity_profile_schemas import (
    PROPERTIES_NOTE,
    EntityProfile,
    PropertyProvenanceSummary,
)
from backend.api.ontology.entity_write_report_schemas import (
    EntityWriteHint,
    EntityWriteStorage,
)
from backend.api.ontology.relationship_schemas import (
    EntityRelationshipRow,
    RelationshipEndpointBrief,
    RelationshipWindow,
)
from backend.api.response_docs import OpenResponse


class TimeseriesSnapshotValue(OpenResponse):
    """Latest value of one time-series property at the snapshot instant."""

    property_name: str
    value_type: str
    value: Any = Field(description="The observed value.")
    observed_at: datetime | None
    first_observed_at: datetime | None
    last_observed_at: datetime | None
    has_open_ended_interval: bool
    source_count: int


class RelationshipSummaryRow(OpenResponse):
    """Compact relationship row: endpoints and interval, no properties or evidence."""

    id: uuid.UUID
    relationship_type: str | None = Field(description="Relationship kind.")
    valid_from: datetime | None
    valid_to: datetime | None
    from_entity_id: uuid.UUID
    to_entity_id: uuid.UUID
    from_entity: RelationshipEndpointBrief | None = None
    to_entity: RelationshipEndpointBrief | None = None
    raw_from_entity_id: uuid.UUID | None = None
    raw_to_entity_id: uuid.UUID | None = None
    direction: str | None = Field(
        default=None, description="Present only when the far endpoint could be loaded."
    )
    entity_id: uuid.UUID | None = Field(
        default=None, description="The far endpoint; conditional, as direction."
    )
    entity_name: str | None = None
    entity_type: str | None = None
    entity_project_id: uuid.UUID | None = Field(
        default=None,
        description="Project that owns the far endpoint; conditional, as direction.",
    )


class EntityTimeseriesSnapshot(OpenResponse):
    as_of: datetime
    values: list[TimeseriesSnapshotValue]


class EntityRow(OpenResponse):
    """An entity row. ``view="summary"`` returns only the required keys (plus
    identifiers); ``view="full"`` adds the content keys, and a ``fields``
    projection narrows ``properties`` and drops the other content keys."""

    id: uuid.UUID
    entity_type: str
    canonical_name: str | None = Field(description="Canonical entity name.")
    mention_count: int
    created_at: datetime | None = Field(
        default=None, title="Record Created At", description="When the record was created."
    )
    updated_at: datetime | None = Field(
        default=None,
        title="Record Updated At",
        description="When the record last changed. Order the page by it to poll for changes.",
    )
    avatar_url: str | None = None
    aliases: list[str] | None = None
    properties: dict[str, Any] | None = Field(default=None, description=PROPERTIES_NOTE)
    source_documents: list[str | None] | None = None
    context_summary: str | None = None
    merged_record_count: int | None = Field(
        default=None, description="Records merged into this entity, counting itself."
    )
    profile: EntityProfile | None = None
    timeseries_snapshot: EntityTimeseriesSnapshot | None = Field(
        default=None, description="Only when the query asked for a snapshot."
    )
    relationships: list[RelationshipSummaryRow] | None = Field(
        default=None, description="Only when the query asked for relationships."
    )
    relationships_window: RelationshipWindow | None = None


class EntityWriteResult(EntityRow):
    """``create_entity``: the rendered entity and whether this call created it."""

    created: bool = Field(
        description="false when `identifiers` matched an existing entity, returned unchanged."
    )
    stored: EntityWriteStorage | None = Field(
        default=None,
        description="What this call stored where. Absent when `identifiers` matched.",
    )
    hints: list[EntityWriteHint] = Field(default_factory=list)


class EntityPage(OpenResponse):
    items: list[EntityRow]
    limit: int
    requested_limit: int
    effective_limit: int
    has_more: bool
    next_cursor: str | None
    total: int | None = Field(description="null unless include_total was requested.")


class TombstoneFacts(OpenResponse):
    """Why an entity id ended; the facts a tombstone and a batch ref share."""

    reason: str | None = Field(
        default=None, description="Why the entity ended, for example `deleted_by_branch_merge`."
    )
    successor_id: uuid.UUID | None = Field(
        default=None,
        description="The entity that took over. Null when none did or the caller cannot read it.",
    )
    deleted_at: datetime | None = None


class EntityTombstoneDetail(TombstoneFacts):
    """What a deleted entity id answers with."""

    code: str = Field(description='Always "entity_deleted".')
    message: str
    requested_id: uuid.UUID
    reason: str
    deleted_at: datetime


class EntityTombstone(OpenResponse):
    """``GET /ontology/entities/{entity_id}`` for a deleted entity (HTTP 410)."""

    detail: EntityTombstoneDetail


class EntityBatchRef(TombstoneFacts):
    """What one requested id resolved to."""

    requested_id: uuid.UUID
    status: Literal["live", "redirect", "tombstone", "not_found"] = Field(
        description=(
            '"live" (the id names a readable entity), "redirect" (merged away: '
            '`entity_id` is the survivor, whose row is in `items`), "tombstone" '
            "(deleted: `reason`, `successor_id` and `deleted_at`), or "
            '"not_found" (no readable entity; missing, hidden and archived-without-'
            "`include_all` look the same)."
        )
    )
    entity_id: uuid.UUID | None = Field(
        default=None, description="The entity that answers: the id itself, or its survivor."
    )


class EntityBatch(OpenResponse):
    items: list[EntityRow] = Field(
        description="Readable entities in request order, then the survivors of redirected ids."
    )
    refs: list[EntityBatchRef] = Field(
        description="One entry per requested id, in request order, so no id is silently omitted."
    )


class SpecializationFacet(OpenResponse):
    entity_id: uuid.UUID
    canonical_name: str
    entity_type: str
    mention_count: int
    depth: int
    parent_entity_id: uuid.UUID
    relationship_id: uuid.UUID
    relationship_type: str
    group_key: str
    group_label: str


class SpecializationFacetGroup(OpenResponse):
    key: str
    label: str
    count: int
    facets: list[SpecializationFacet]


class EntityFacetMap(OpenResponse):
    """Specializations reachable from the entity, grouped for navigation."""

    schema_: str = Field(alias="schema", description='"lodge.ontology.entity_facet_map.v1".')
    root_entity_id: uuid.UUID
    relationship_type: str
    total_facets: int
    max_depth: int
    truncated: bool
    groups: list[SpecializationFacetGroup]


class EntitySource(OpenResponse):
    document_id: uuid.UUID | None = Field(description="null for a non-document source link.")
    source_link_id: uuid.UUID | None
    asset_kind: str
    asset_id: str
    locator: dict[str, Any] | None
    url: str | None
    title: str | None
    association: str = Field(description='"extracted" or "attached".')


class EntityProposalCounts(OpenResponse):
    proposed: int
    accepted: int
    rejected: int
    superseded: int
    manual_asserted: int


class ResolvedRecord(OpenResponse):
    id: uuid.UUID
    project_id: uuid.UUID
    canonical_name: str | None
    entity_type: str
    properties: dict[str, Any]


class EntityDetail(OpenResponse):
    """``GET /ontology/entities/{entity_id}``."""

    id: uuid.UUID
    requested_id: uuid.UUID = Field(
        description="The id the request named. Differs from `id` when it was merged away."
    )
    resolved_records: list[ResolvedRecord] | None = None
    redirect: bool = Field(
        description="true when `requested_id` was merged away and this is its surviving entity."
    )
    project_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "The project that owns the entity, which can differ from the request's"
            " `project_id` for a record of another project. null for a published-app viewer."
        ),
    )
    entity_type: str
    canonical_name: str | None = Field(description="Canonical entity name.")
    aliases: list[str]
    properties: dict[str, Any] = Field(description=PROPERTIES_NOTE)
    mention_count: int
    context_summary: str
    merged_record_count: int
    profile: EntityProfile | None
    relationships: list[EntityRelationshipRow]
    relationships_window: RelationshipWindow
    merged_member_names: list[str] | None = Field(
        default=None, description="Other names merged into this entity."
    )
    facet_map: EntityFacetMap
    sources: list[EntitySource]
    source_documents: list[str | None] = Field(description="sources[].document_id, in order.")
    resolution_state: str = Field(description='"resolved", "pending", or "ungoverned".')
    property_provenance: dict[str, PropertyProvenanceSummary]
    property_provenance_summary_status: str | None = Field(
        default=None,
        description='"unavailable_profile_refresh" when property_provenance could not be built.',
    )
    proposal_counts: EntityProposalCounts
    entity_type_icon: str | None = Field(
        default=None, description="Icon chosen for the entity type, or null."
    )
    entity_type_color: str | None = Field(
        default=None, description="#rrggbb color chosen for the entity type, or null."
    )


class EntityTypeFacet(OpenResponse):
    name: str
    count: int | None = Field(description="null when include_type_counts is false.")
    latest_at: datetime | None
    display_name: str | None = None
    icon: str | None = None
    color: str | None = None


class FacetValueCount(OpenResponse):
    value: str
    count: int


class EntityPropertyFacet(OpenResponse):
    """Filter statistics for one property; which keys appear depends on value_type."""

    key: str
    value_type: str
    pending: bool | None = Field(
        default=None, description="true when the statistics are not computed yet."
    )
    count: int | None = None
    min: float | str | None = Field(default=None, description="number and date properties.")
    max: float | str | None = Field(default=None, description="number and date properties.")
    top_values: list[FacetValueCount] | None = None


class EntityFacets(OpenResponse):
    entity_types: list[EntityTypeFacet] = Field(
        default_factory=list, description="Empty when include_entity_types is false."
    )
    filterable_properties: list[EntityPropertyFacet]
    filter_format: str
    source: str | None = Field(default=None, description='"live", "cache", or "mixed".')
    partial: bool | None = None
    stale: bool | None = None
    as_of: datetime | None = None


class PropertyValuePage(OpenResponse):
    key: str
    values: list[FacetValueCount]
    total_values: int
    offset: int
    has_more: bool


class EntityRelationshipsBatchItem(OpenResponse):
    entity_id: uuid.UUID
    relationships: list[EntityRelationshipRow] = Field(
        description='view="summary" rows omit properties and the evidence metadata.'
    )
    relationships_window: RelationshipWindow


class EntityRelationshipsBatch(OpenResponse):
    valid_at: datetime | None
    valid_from: datetime | None
    valid_to: datetime | None
    items: list[EntityRelationshipsBatchItem]
    refs: list[EntityBatchRef] | None = Field(
        default=None,
        title="EntityBatchRefs",
        description=(
            "One entry per requested id, in request order, when the request listed "
            "`entity_ids`: merged ids redirect to their survivor, deleted ids carry "
            "their tombstone and unreadable ids are `not_found`."
        ),
    )


__all__ = [
    "EntityWriteResult",
    "EntityBatch",
    "EntityDetail",
    "EntityFacetMap",
    "EntityFacets",
    "EntityPage",
    "EntityPropertyFacet",
    "EntityProposalCounts",
    "EntityRelationshipsBatch",
    "EntityRelationshipsBatchItem",
    "EntityRow",
    "EntitySource",
    "EntityTimeseriesSnapshot",
    "EntityTypeFacet",
    "FacetValueCount",
    "PropertyValuePage",
    "RelationshipSummaryRow",
    "SpecializationFacet",
    "SpecializationFacetGroup",
    "TimeseriesSnapshotValue",
]
