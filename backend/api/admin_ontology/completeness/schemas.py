"""Schemas for the admin ontology completeness endpoint."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel

from backend.modules.assets import AssetTagView

OntologyCoverageStatus = Literal[
    "disabled",
    "contract_incomplete",
    "needs_review",
    "blocked",
    "missing_mapping",
    "never_materialized",
    "running",
    "failed",
    "stale",
    "partial",
    "up_to_date",
]

OntologyProfileStatus = Literal["missing", "stale", "current", "unknown"]


class OntologyCompletenessPolicy(BaseModel):
    scope: str
    tabular_trigger: str
    document_trigger: str
    freshness_basis: str


class OntologyCompletenessContractPolicy(BaseModel):
    """The projection policy that governs an asset, in the shape the contract editor edits.

    ``policy_id`` is None when no row applies; ``inherited`` is True when the
    governing row is project- or tenant-wide rather than the asset's own.
    """

    policy_id: Optional[uuid.UUID]
    inherited: bool
    entity_type_scope: Literal["selected", "unbounded"]
    relationship_type_scope: Literal["selected", "unbounded"]
    allowed_entity_types: list[str]
    allowed_relationship_types: list[str]
    tabular_entity_projection_mode: Literal["mapping", "agent_rows"]


class OntologyCompletenessSummary(BaseModel):
    total_assets: int = 0
    mapped_assets: int = 0
    disabled_assets: int = 0
    contract_incomplete_assets: int = 0
    blocked_assets: int = 0
    needs_review_assets: int = 0
    missing_mapping_assets: int = 0
    never_materialized_assets: int = 0
    running_assets: int = 0
    failed_assets: int = 0
    stale_assets: int = 0
    partial_assets: int = 0
    up_to_date_assets: int = 0


class OntologyCompletenessMappingRow(BaseModel):
    mapping_id: uuid.UUID
    name: str
    version: int
    status: OntologyCoverageStatus
    reason: str
    latest_run_id: Optional[uuid.UUID] = None
    latest_run_status: Optional[str] = None
    #: The latest run's full error, set only while that failed run is the mapping's status.
    latest_error: Optional[str] = None
    latest_run_started_at: Optional[datetime] = None
    latest_run_completed_at: Optional[datetime] = None
    latest_success_run_id: Optional[uuid.UUID] = None
    latest_success_status: Optional[str] = None
    latest_success_completed_at: Optional[datetime] = None
    entity_count: int = 0
    relationship_count: int = 0
    failed_row_count: int = 0


class OntologyCompletenessAssetRow(BaseModel):
    asset_id: uuid.UUID
    asset_kind: str
    name: str
    row_count: int
    updated_at: Optional[datetime]
    live_transaction_id: Optional[uuid.UUID]
    schema_fingerprint: str
    status: OntologyCoverageStatus
    reason: str
    contract_mode: str
    contract_status: str
    contract_reason: str
    missing_contract_items: list[str]
    required_components: list[str]
    disabled_components: list[str]
    entity_types: list[str]
    resolution_modes: dict[str, str]
    relationship_projectors: list[str]
    contract_policy: OntologyCompletenessContractPolicy
    mapping_count: int
    profile_status: OntologyProfileStatus
    latest_profile_at: Optional[datetime] = None
    latest_profile_transaction_id: Optional[uuid.UUID] = None
    latest_materialized_at: Optional[datetime] = None
    latest_materialization_status: Optional[str] = None
    entity_count: int = 0
    relationship_count: int = 0
    failed_row_count: int = 0
    mappings: list[OntologyCompletenessMappingRow]
    tags: list[AssetTagView] = []
    note: Optional[str] = None


class OntologyCompletenessQueueHealth(BaseModel):
    eligible_documents: int = 0
    executions: int = 0
    documents_without_execution: int = 0
    documents_with_multiple_executions: int = 0
    invalid_dedupe_key_executions: int = 0
    queued: int = 0
    running: int = 0
    succeeded: int = 0
    dead_letter: int = 0
    cancelled: int = 0
    non_succeeded_executions: int = 0
    stale_succeeded_executions: int = 0
    oldest_queued_at: Optional[datetime] = None
    oldest_running_started_at: Optional[datetime] = None
    oldest_dead_lettered_at: Optional[datetime] = None
    oldest_cancelled_at: Optional[datetime] = None


class OntologyCompletenessResponse(BaseModel):
    project_id: uuid.UUID
    policy: OntologyCompletenessPolicy
    summary: OntologyCompletenessSummary
    assets: list[OntologyCompletenessAssetRow]
    document_entity_queue: OntologyCompletenessQueueHealth
