"""Response schemas for materialized entity profiles and redaction markers.

``entity_profile_to_public_dict`` (backend/modules/ontology/entity_profiles/
serialization.py) builds the profile. Its claim groups, provenance summary,
source counts and generated fields are persisted JSON written by both the
Python and the SQL materializers, and older rows may lack keys, so every
field inside those blocks is optional. Documented, not enforced: see
``backend/api/response_docs.py``.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import Field, RootModel

from backend.api.ontology.entity_write_report_schemas import (
    EntityWriteHint,
    EntityWriteStorage,
)
from backend.api.response_docs import OpenResponse

PROPERTIES_NOTE = "Caller-defined values. Properties the viewer cannot read are absent."


class PropertyProvenanceSummary(OpenResponse):
    property_name: str | None = None
    evidence_count: int | None = None
    source_kinds: list[str] | None = None
    has_conflict: bool | None = None
    statuses: list[str] | None = None
    # Persisted JSON from more than one writer: kept as the stored string.
    latest_recorded_at: str | None = None


class ProfileClaimGroup(OpenResponse):
    """Evidence collected for one property, with its current value."""

    property_name: str | None = None
    current_value: Any = Field(default=None, description="Readable current value.")
    evidence_count: int | None = None
    source_kinds: list[str] | None = None
    source_counts: dict[str, int] | None = None
    value_fingerprints: list[str] | None = None
    value_fingerprint_count: int | None = None
    value_fingerprints_complete: bool | None = None
    has_conflict: bool | None = None
    statuses: list[str] | None = None
    # Persisted JSON from more than one writer: kept as the stored string.
    latest_recorded_at: str | None = None
    confidence: float | None = None


class ProfileProvenanceSummary(OpenResponse):
    property_count: int | None = None
    claim_group_count: int | None = None
    claim_group_total_count: int | None = None
    claim_groups_complete: bool | None = None
    property_total_count: int | None = None
    properties_complete: bool | None = None
    property_summaries: dict[str, PropertyProvenanceSummary] | None = None
    conflict_count: int | None = None
    evidence_count: int | None = None


class ProfileSourceCounts(OpenResponse):
    property_provenance: int | None = None
    tabular_contributions: int | None = None
    document_contributions: int | None = None
    source_contributions: int | None = None
    source_kinds: dict[str, int] | None = None
    projection_runs: int | None = None


class ProfileFreshness(OpenResponse):
    status: str | None = Field(default=None, description='"fresh", "stale", or "missing".')
    source_fingerprint: str | None = None
    materialized_at: datetime | None = None
    last_source_at: datetime | None = None


class ProfileUserEdits(OpenResponse):
    fields: list[str] = Field(
        description='Fields a person overrode, e.g. "summary" or "properties.status".'
    )
    last_edited_at: datetime | None


class ProfileGeneratedFields(OpenResponse):
    """What the materializer produced before any user edits."""

    display_name: str | None = None
    summary: str | None = None
    properties: dict[str, Any] | None = Field(default=None, description=PROPERTIES_NOTE)


SOURCE_WRITEBACK_NOTE = (
    "What happened to the source cells the edited values were read from, one item per "
    "property and mapping: status written, overwritten, unchanged, or not_written (kept in "
    "Lodge, listed for a retry), with the reason and where the cell is."
)


class EntityProfile(OpenResponse):
    """The materialized, user-editable profile of one entity."""

    id: uuid.UUID
    entity_id: uuid.UUID
    display_name: str
    summary: str | None = Field(description='"" when it would reveal a redacted value.')
    properties: dict[str, Any] = Field(description=PROPERTIES_NOTE)
    claim_groups: list[ProfileClaimGroup]
    conflicts: list[ProfileClaimGroup] = Field(description="Claim groups with conflicting values.")
    provenance_summary: ProfileProvenanceSummary
    source_counts: ProfileSourceCounts
    freshness: ProfileFreshness
    user_edits: ProfileUserEdits
    generated_fields: ProfileGeneratedFields
    projection_run_id: uuid.UUID | None
    stored: EntityWriteStorage | None = Field(
        default=None, description="What this edit stored where."
    )
    hints: list[EntityWriteHint] = Field(
        default_factory=list,
        description=(
            "Advisory. Empty in a bulk edit's per-item profile: relationship hints are in "
            "the batch `hints`."
        ),
    )
    source_writeback: list[dict[str, Any]] = Field(
        default_factory=list, description=SOURCE_WRITEBACK_NOTE
    )


class CurrentEntityProfileEdit(OpenResponse):
    """Current admitted fields after an edit; the full derived cache is withheld."""

    view: Literal["current"]
    entity_id: uuid.UUID
    display_name: str
    summary: str | None
    properties: dict[str, Any]
    stored: EntityWriteStorage
    hints: list[EntityWriteHint]
    source_writeback: list[dict[str, Any]] = Field(
        default_factory=list, description=SOURCE_WRITEBACK_NOTE
    )


class EntityProfileEditResponse(RootModel[EntityProfile | CurrentEntityProfileEdit]):
    """Full consolidated profile when admitted, otherwise a labeled current view."""


__all__ = [
    "PROPERTIES_NOTE",
    "EntityProfile",
    "EntityProfileEditResponse",
    "ProfileClaimGroup",
    "ProfileFreshness",
    "ProfileGeneratedFields",
    "ProfileProvenanceSummary",
    "ProfileSourceCounts",
    "ProfileUserEdits",
    "PropertyProvenanceSummary",
]
