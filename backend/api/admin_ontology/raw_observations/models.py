"""Pydantic request/response models for the raw-observations triage API."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class RawObservationGroup(BaseModel):
    """One unresolved (observation_kind, normalized_name) triage group."""

    observation_kind: str
    normalized_name: str
    display_name: str
    count: int
    first_seen: datetime
    last_seen: datetime
    sample_contexts: list[str]
    sample_source_asset_ids: list[uuid.UUID]


class RawObservationGroupList(BaseModel):
    groups: list[RawObservationGroup]
    truncated: bool


class RawObservationGroupRef(BaseModel):
    """Addresses every row in one triage group."""

    project_id: uuid.UUID
    observation_kind: str = Field(max_length=64)
    normalized_name: str = Field(max_length=512)


class RawObservationBind(RawObservationGroupRef):
    canonical_name: str = Field(min_length=1, max_length=64)


class RawObservationGroupUpdate(BaseModel):
    updated: int
    alias_learned: bool = False
    recovered_edges: int = 0


class PropertyBind(BaseModel):
    project_id: uuid.UUID
    observation_kind: str  # entity_property | relationship_property
    normalized_name: str
    canonical_name: str
    value_type: str = "string"
    create_definition: bool = True


class PropertyBindResponse(BaseModel):
    observations_resolved: int
    entities_migrated: int
    typed_rows_synced: int


class RebindSweepRequest(BaseModel):
    project_id: uuid.UUID


class RebindSweepResponse(BaseModel):
    observations_scanned: int
    rebound: int
    edges_created: int
    edges_flagged_review: int
    denials_recorded: int
    skipped_missing_endpoint: int
    skipped_payload_insufficient: int
    documents_touched: int


class TypeProposal(BaseModel):
    observation_kind: str
    normalized_name: str
    display_name: str
    observation_count: int
    document_count: int
    sample_contexts: list[str]


class TypeProposalList(BaseModel):
    proposals: list[TypeProposal]


class TypeProposalApprove(BaseModel):
    project_id: uuid.UUID
    observation_kind: str
    normalized_name: str
    name: str
    display_name: str
    description: str | None = None


class TypeProposalApproveResponse(BaseModel):
    created: bool
    bound: int
    recovered_edges: int


class CurationCounts(BaseModel):
    """Tab badges for the Graph Curation page (one fetch, four counts)."""

    facts_pending: int
    duplicates_pending: int
    unbound_groups: int
    extractions_pending: int
