"""API schemas for governed DataTable-to-ontology mappings."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from pydantic import field_validator, model_validator
from sqlmodel import Field, SQLModel

from backend.core.runtime.health import RunHealth

_RUN_COUNT_FIELDS = ("row_count", "entity_count", "relationship_count", "failed_row_count")


LEGACY_COUNTS_REASON = "recorded before committed counts were tracked"


#: ``execution_options`` key of a run that kept an earlier load's results
#: (``tabular_mapping.materialization.unchanged_input``): ``run_id`` and
#: ``source_transaction_id`` of that load.
UNCHANGED_INPUT_OF_OPTION = "unchanged_input_of"
#: ``execution_options`` key holding the digest of the source rows a run read:
#: its mapping's row filter applied to its source transaction. Server-only:
#: the run read leaves it out, since it would let a reader confirm a guess
#: about rows of a small table.
INPUT_DIGEST_OPTION = "input_digest"


def kept_origin(execution_options: object) -> dict[str, Any] | None:
    """The load a run kept instead of loading, or None if the run loaded."""

    if not isinstance(execution_options, dict):
        return None
    origin = execution_options.get(UNCHANGED_INPUT_OF_OPTION)
    if isinstance(origin, dict) and origin.get("run_id"):
        return origin
    return None


def committed_counts_unavailable_reason(status: object, execution_options: object) -> str | None:
    """Why a failed run's counters cannot be shown as facts, or ``None``.

    The counters of a failed run are what it committed before failing, and the
    run says so with a ``committed_counts`` marker of status ``ledger``. A
    ``unavailable`` marker carries its own reason. A failed run with no marker
    predates the marker: its stored 0 is only the column default, so the API
    reports null instead of presenting it as a fact.
    """

    if status != "failed":
        return None
    counted = (
        execution_options.get("committed_counts") if isinstance(execution_options, dict) else None
    )
    if isinstance(counted, dict):
        if counted.get("status") == "ledger":
            return None
        if counted.get("status") == "unavailable":
            return str(counted.get("reason") or "unknown")
    return LEGACY_COUNTS_REASON


class TabularOntologyProfileRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: uuid.UUID
    datatable_id: uuid.UUID
    source_transaction_id: Optional[uuid.UUID]
    schema_fingerprint: str
    profile_fingerprint: str
    row_count: int
    column_profiles: list[dict]
    candidate_keys: list[dict]
    candidate_relationships: list[dict]
    glossary_matches: list[dict]
    warnings: list[str]
    captured_at: datetime
    created_at: datetime
    updated_at: datetime


class TabularOntologyProposalRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: uuid.UUID
    datatable_id: uuid.UUID
    profile_id: uuid.UUID
    status: str
    title: str
    proposal: dict
    mapping_config: dict
    confidence: float
    warnings: list[str]
    created_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime


class TabularOntologyMappingRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: uuid.UUID
    datatable_id: uuid.UUID
    proposal_id: Optional[uuid.UUID]
    version: int
    status: str
    name: str
    schema_fingerprint: str
    mapping_config: dict
    approved_by: Optional[uuid.UUID]
    approved_at: datetime
    automatic_refresh_paused_at: Optional[datetime] = None
    automatic_refresh_paused_by: Optional[uuid.UUID] = None
    # How Lodge edits of this mapping's values are written back to their source.
    source_writeback: dict = {}
    created_at: datetime
    updated_at: datetime
    projector_status: Optional["TabularOntologyProjectorStatusRead"] = None
    latest_purge_run: Optional[dict] = None


class TabularOntologyMaterializationRunRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: uuid.UUID
    datatable_id: uuid.UUID
    mapping_id: uuid.UUID
    source_transaction_id: Optional[uuid.UUID]
    schema_fingerprint: str
    status: str
    started_at: datetime
    first_claimed_at: Optional[datetime] = None
    completed_at: Optional[datetime]
    actor_id: Optional[uuid.UUID]
    #: ``None`` (with ``counts_unavailable_reason``) when a failed run's
    #: committed counts could not be established.
    row_count: Optional[int]
    entity_count: Optional[int]
    relationship_count: Optional[int]
    failed_row_count: Optional[int]
    counts_unavailable_reason: Optional[str] = None
    #: Source-row references to a relationship target that does not exist;
    #: the projection run's relationship stage samples them.
    unresolved_target_count: int = 0
    failures: list[dict]
    lease_expires_at: Optional[datetime]
    stage: Optional[str]
    active_stage_started_at: Optional[datetime] = None
    active_stage_heartbeat_at: Optional[datetime] = None
    phase_progress: dict = Field(default_factory=dict)
    rows_processed: int
    rows_total: int
    error: Optional[str]
    cancel_requested_at: Optional[datetime]
    execution_options: dict
    created_at: datetime
    updated_at: datetime
    #: The shared lifecycle's answer to "is this run healthy", computed once
    #: and rendered everywhere. Without it the UI polls an unbounded loop
    #: showing a spinner, and a run that has not moved in twelve minutes looks
    #: exactly like a run that is finishing its last batch.
    health: RunHealth
    property_index: Optional["TabularOntologyPropertyIndexRunRead"] = None
    #: Queued runs of every tenant ahead of this one on the shared worker, in
    #: fair turn order. ``None`` unless the run is queued. 0 means it is next
    #: once a worker is free; runs already executing are not counted.
    queue_position: Optional[int] = None
    #: About how many seconds until a queued run starts, from its project's
    #: running and queued runs and its recent run times. A lower bound: waits
    #: on other tenants, linked mappings and worker start-up are not counted.
    #: ``None`` unless the run is queued or when no finished run exists to
    #: estimate from.
    estimated_wait_seconds: Optional[int] = None
    #: The earlier load whose results this run kept, because the rows its
    #: mapping reads had not changed. ``None`` for a run that loaded.
    unchanged_input_of_run_id: Optional[uuid.UUID] = None

    @model_validator(mode="after")
    def _withhold_uncounted_totals(self) -> "TabularOntologyMaterializationRunRead":
        reason = committed_counts_unavailable_reason(self.status, self.execution_options)
        if reason is not None:
            self.counts_unavailable_reason = reason
            for name in _RUN_COUNT_FIELDS:
                setattr(self, name, None)
        if self.execution_options and INPUT_DIGEST_OPTION in self.execution_options:
            self.execution_options = {
                key: value
                for key, value in self.execution_options.items()
                if key != INPUT_DIGEST_OPTION
            }
        kept = kept_origin(self.execution_options)
        if kept is not None:
            self.unchanged_input_of_run_id = uuid.UUID(str(kept["run_id"]))
        return self

    @field_validator(
        "started_at",
        "first_claimed_at",
        "completed_at",
        "lease_expires_at",
        "active_stage_started_at",
        "active_stage_heartbeat_at",
        "cancel_requested_at",
        "created_at",
        "updated_at",
        mode="before",
    )
    @classmethod
    def _timestamps_are_utc(cls, value: datetime | None) -> datetime | None:
        """PostgreSQL's naive run timestamps contain UTC wall-clock values."""

        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


class TabularOntologyPropertyIndexRunRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    materialization_run_id: uuid.UUID
    replaces_run_id: Optional[uuid.UUID] = None

    @field_validator("status", mode="before")
    @classmethod
    def _public_status(cls, value: str) -> str:
        return (
            value.removesuffix("_v2")
            if value in {"queued_v2", "running_v2", "stalled_v2"}
            else value
        )

    status: str
    stage: str
    rows_processed: int
    rows_total: int
    cursor_entity_id: Optional[uuid.UUID]
    error: Optional[str]
    cancel_requested_at: Optional[datetime]
    completed_at: Optional[datetime]
    active_stage_started_at: Optional[datetime]
    active_stage_heartbeat_at: Optional[datetime]
    telemetry: dict
    created_at: datetime
    updated_at: datetime
    health: RunHealth

    @field_validator(
        "active_stage_started_at",
        "active_stage_heartbeat_at",
        "cancel_requested_at",
        "completed_at",
        "created_at",
        "updated_at",
        mode="before",
    )
    @classmethod
    def _timestamps_are_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


class TabularOntologyProjectMaterializationRunRead(TabularOntologyMaterializationRunRead):
    """Materialization run with the operator-facing source labels."""

    mapping_name: str
    datatable_name: str


class TabularOntologyProjectorLastRunRead(SQLModel):
    """Compact run summary embedded in tabular projector status."""

    id: uuid.UUID
    status: str
    projection_run_id: Optional[uuid.UUID] = None
    projection_status: Optional[str] = None
    stage_statuses: dict = Field(default_factory=dict)
    started_at: datetime
    completed_at: Optional[datetime]
    row_count: Optional[int]
    entity_count: Optional[int]
    relationship_count: Optional[int]
    failed_row_count: Optional[int]
    counts_unavailable_reason: Optional[str] = None


class TabularOntologyRelationshipProjectorStatusRead(SQLModel):
    """Computed readiness for one deterministic relationship projector."""

    projector_key: str
    projector_id: str
    projector_label: str
    projection_stage: str
    relationship_type: str
    source_columns: list[str]
    target_mapping_id: Optional[uuid.UUID]
    #: The active mapping ``target_mapping_id`` resolves to through its
    #: lineage; None when no active mapping carries it any more.
    current_target_mapping_id: Optional[uuid.UUID] = None
    target_identity_columns: list[str]
    target_entity_type: Optional[str]
    #: The identity namespace targets are matched by, instead of a target
    #: mapping's rows; None for a mapping-based relationship.
    target_identifier_namespace: Optional[str] = None
    #: The type of the records the source column holds ids of, whose claim in
    #: ``target_identifier_namespace`` is the value matched; None for values.
    source_record_entity_type: Optional[str] = None
    #: The project of those records when it is not the mapping's own.
    source_record_project_id: Optional[uuid.UUID] = None
    #: The project that owns the targets when it is not the mapping's own.
    target_project_id: Optional[uuid.UUID] = None
    preview_relationship_count: Optional[int]
    preview_relationship_count_is_upper_bound: bool
    stale_cleanup_scope: str
    graph_diff_summary: dict


class TabularOntologyProjectorStatusRead(SQLModel):
    """Computed readiness for the registered tabular entity projector."""

    projector_key: str
    projector_id: str
    projector_label: str
    projection_stage: str
    source_asset_kind: str
    source_asset_id: uuid.UUID
    source_materialization_id: Optional[uuid.UUID]
    graph_eligible: bool
    graph_eligible_reason: str
    policy_id: str
    policy_mode: str
    dispatches_on_event: bool
    stage_order: list[str]
    checkpoint_asset_keys: list[str]
    identity_columns: list[str]
    aggregation: str
    schema_current: bool
    missing_required_fields: list[str]
    validation_errors: list[str]
    preview_entity_count: Optional[int]
    preview_entity_count_is_upper_bound: bool
    relationship_mapping_count: int
    relationship_projectors: list[TabularOntologyRelationshipProjectorStatusRead] = Field(
        default_factory=list
    )
    last_run: Optional[TabularOntologyProjectorLastRunRead] = None


__all__ = [
    "TabularOntologyMappingRead",
    "TabularOntologyMaterializationRunRead",
    "TabularOntologyPropertyIndexRunRead",
    "TabularOntologyProjectMaterializationRunRead",
    "TabularOntologyProfileRead",
    "TabularOntologyProjectorLastRunRead",
    "TabularOntologyProjectorStatusRead",
    "TabularOntologyProposalRead",
    "TabularOntologyRelationshipProjectorStatusRead",
]
