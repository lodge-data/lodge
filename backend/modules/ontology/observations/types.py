"""Contracts for positional observation feeds and their results."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Sequence

from backend.models.knowledge.entity_type_definitions import STRATUM_OPERATIONAL


@dataclass(frozen=True)
class PositionalFeed:
    """Everything that distinguishes one observation feed from another."""

    entity_type: str
    entity_display_name: str
    entity_description: str
    table_display_name: str
    source: str
    physical_name_hint: str
    # Rows are keyed so a replayed batch upserts rather than duplicating, and
    # two observers reporting the same instant remain two rows of evidence.
    fix_key: Sequence[str]
    identity_column: str
    name_column: str
    time_series: Sequence[dict[str, Any]]
    properties: Sequence[dict[str, Any]]
    mapping_title: str
    icon: str | None = None
    color: str | None = None
    stratum: str = STRATUM_OPERATIONAL
    operational_config: dict[str, Any] | None = None
    # Binds the time-series columns to the geo track system, which is what puts
    # a feed on the map. Absent for feeds whose coordinates are not geographic.
    geo_track_binding: dict[str, Any] | None = None
    projection_trigger_kind: str = "positional_feed"
    property_mappings: Sequence[dict[str, Any]] = field(default_factory=tuple)
    relationship_mappings: Sequence[dict[str, Any]] = field(default_factory=tuple)
    # Source evidence retained in the DataTable but intentionally excluded
    # from both the ontology type schema and Entity.properties.
    evidence_columns: Sequence[dict[str, Any]] = field(default_factory=tuple)
    # Approved mapping-owned projections. Adapters seed these defaults once;
    # operators may replace them through ordinary mapping versioning.
    observation_bindings: dict[str, Any] | None = None
    # The mapping's ``identity_resolution`` block: a real-world key other tables
    # can claim to describe the same objects (see ``identity_claims``).
    identity_resolution: dict[str, Any] | None = None


@dataclass(frozen=True)
class PositionalBatchResult:
    datatable_id: uuid.UUID
    mapping_id: uuid.UUID
    observation_count: int
    # Distinct resolved identities this batch concerned. Deliberately NOT a
    # count of entity rows: an entity's canonical_name comes from name_column,
    # which is a human-facing label and need not equal the identity column. A
    # count that joins identities against names is silently zero for any feed
    # where those differ, which is exactly what happened here -- the ontology
    # held five objects while the log cheerfully reported "0 entities touched".
    identity_count: int
    rematerialized: bool
    spatial_projection_count: int = 0
    state_observation_count: int = 0
    relationships_asserted: int = 0
    relationships_unresolved: int = 0
    failed_rows: int = 0
