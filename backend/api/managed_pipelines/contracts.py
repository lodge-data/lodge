"""Request and response contracts for managed-pipeline admin routes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from backend.core.connectors.security.grants import ConnectionAccess
from backend.models.connectors.configs import ConnectorConfigRead
from backend.models.pipelines import (
    ManagedPipelineDefinitionRead,
    ManagedPipelineRunStatus,
)
from backend.models.transforms import TransformCreate, TransformRead
from backend.modules.managed_pipelines.connector_pipelines.reruns import (
    REPLAY_CONNECTOR_CONFIG_KEY,
)
from backend.modules.managed_pipelines.test_scenarios import SCENARIO_FINGERPRINT_KEY
from backend.modules.managed_pipelines.trigger_events import TRIGGER_EVENT_FINGERPRINT_KEYS


class ManagedPipelineRunStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trigger_key: Optional[str] = Field(default=None, max_length=128)
    run_key: Optional[str] = Field(default=None, min_length=1, max_length=256)
    input_fingerprints: dict[str, Any] = Field(default_factory=dict)
    target_node_keys: list[str] = Field(default_factory=list, max_length=64)
    include_downstream: bool = False
    start_node_keys: list[str] = Field(default_factory=list, max_length=64)
    test_case_id: Optional[str] = Field(default=None, max_length=128)
    reprocess_all_documents: bool = Field(
        default=False,
        description=(
            "Give function nodes every document of their upstream connector, "
            "not only the ones its latest sync changed. Use after editing a "
            "function to backfill its output over the connector's history."
        ),
    )


class ManagedPipelineGraphResponse(BaseModel):
    generated_at: datetime
    definition_id: uuid.UUID
    definition_name: str
    definition_triggers_enabled: bool
    definition_version: int
    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]]
    triggers: list[dict[str, Any]]
    asset_lineage_edges: list[dict[str, Any]]
    materializations: list[dict[str, Any]]
    sensors: list[dict[str, Any]]
    warnings: list[dict[str, Any]]
    ontology_contracts: list[dict[str, Any]] = []
    # Datatables this pipeline has produced. Lets the editor offer
    # "Generate ontology mapping for {table}" when an empty-bindings
    # sensor row needs an actionable target.
    output_datatables: list[dict[str, Any]] = []


class ManagedPipelineRunPreviewRequest(BaseModel):
    trigger_key: Optional[str] = Field(default=None, max_length=128)


class ConnectorDownstreamTransformRequest(BaseModel):
    transform_id: uuid.UUID
    #: The existing pipeline to add the transform to. Pipelines are never created here.
    definition_id: uuid.UUID
    published_only: bool = False
    operation_config_overrides: dict[str, Any] = Field(default_factory=dict)


class ManagedPipelineBackfillCreateRequest(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=2048)
    window_start: Optional[datetime] = None
    window_end: Optional[datetime] = None


class ManagedPipelineRunPreviewResponse(BaseModel):
    generated_at: datetime
    definition_id: uuid.UUID
    definition_name: str
    definition_triggers_enabled: bool
    definition_version: int
    trigger: Optional[dict[str, Any]]
    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]]
    warnings: list[dict[str, Any]]


class PipelineNodeConnectorCreateRequest(BaseModel):
    connector_type: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=256)
    config: dict[str, Any] = Field(default_factory=dict)
    credentials: dict[str, Any] = Field(default_factory=dict)
    reuse_credentials_from_connector_id: Optional[uuid.UUID] = None
    account_id: Optional[uuid.UUID] = None
    access: ConnectionAccess = Field(default_factory=ConnectionAccess)


class PipelineNodeConnectorBindRequest(BaseModel):
    connector_id: uuid.UUID
    connector_config: Optional[dict[str, Any]] = None


class PipelineNodeConnectorResponse(BaseModel):
    definition: ManagedPipelineDefinitionRead
    connector: ConnectorConfigRead


class PipelineNodeTransformCreateRequest(BaseModel):
    transform: TransformCreate
    operation_config_overrides: dict[str, Any] = Field(default_factory=dict)


class PipelineNodeTransformBindRequest(BaseModel):
    transform_id: uuid.UUID
    operation_config_overrides: dict[str, Any] = Field(default_factory=dict)


class PipelineNodeTransformResponse(BaseModel):
    definition: ManagedPipelineDefinitionRead
    transform: TransformRead


class ManagedPipelineNodeTypeResponse(BaseModel):
    key: str
    node_type: str
    category: str
    label: str
    description: str
    icon: str
    color: str
    draft_config_schema: dict[str, Any]
    executable_required_config: list[str]
    optional_config: list[str]
    default_config: dict[str, Any]
    input_ports: list[dict[str, Any]]
    output_ports: list[dict[str, Any]]
    emitted_events: list[str]
    progress_events: list[str]
    run_scopes: list[str]
    materialized_asset_kinds: list[str]
    runtime_handler: Optional[str] = None
    concrete_type: Optional[str] = None


_WORKER_ONLY_FINGERPRINT_KEYS = {
    "completed_connector_id",
    "completed_ingestion_job_id",
    # Set only by tabular source replay, which reuses a past sync's settings.
    REPLAY_CONNECTOR_CONFIG_KEY,
    # Server-set only, from a saved scenario resolved through test_case_id. A
    # scenario carries node_fixtures, which SUBSTITUTE a node's output instead
    # of executing it, so honouring one from the request body would let a
    # caller skip a governed node on a live run and feed rows of their own
    # choosing into a governed operation.
    SCENARIO_FINGERPRINT_KEY,
    # Trigger inputs reach a run only through a trigger event (signed webhook
    # or the trigger-runs route), which validates them against the trigger's
    # payload_schema and records the delivery.
    *TRIGGER_EVENT_FINGERPRINT_KEYS,
}


# How often the SSE stream re-reads the pipeline run from the DB. Same
# 750ms cadence as the IngestionJob stream (see ``backend/api/jobs/stream.py``)
# for consistency: fast enough that node transitions feel instant in
# the UI, slow enough that a long-idle stream is not expensive.
_RUN_STREAM_POLL_INTERVAL_SECONDS = 0.75
_RUN_STREAM_HEARTBEAT_INTERVAL_SECONDS = 15.0
_RUN_STREAM_MAX_DURATION_SECONDS = 14_400  # 4h, matches the worker time_limit
_RUN_TERMINAL_STATUSES = frozenset(
    {
        ManagedPipelineRunStatus.SUCCEEDED.value,
        ManagedPipelineRunStatus.FAILED.value,
        ManagedPipelineRunStatus.BLOCKED.value,
        ManagedPipelineRunStatus.CANCELLED.value,
        ManagedPipelineRunStatus.SKIPPED.value,
    }
)


class DownstreamSweepStatusRead(BaseModel):
    sweep_id: str
    label: str
    applicable: bool
    status: str
    reason: Optional[str] = None
    last_run_at: Optional[datetime] = None
    next_run_at: Optional[datetime] = None
    events_behind: Optional[int] = None


class StepOutputDestination(BaseModel):
    """Where one step's new outputs land on its next run."""

    node_key: str
    output_folder_id: Optional[uuid.UUID] = Field(
        description="The folder the step names. Null uses the pipeline's destination."
    )
    folder_id: Optional[uuid.UUID] = Field(
        description="The folder new outputs land in now. Null is the project root."
    )
    folder_name: Optional[str] = Field(description="Name of that folder. Null is the project root.")
    inherited: bool = Field(description="The step uses the pipeline's destination.")
    chosen_unavailable: bool = Field(
        description="The named folder is trashed or private, so outputs use the pipeline's."
    )


class PipelineOutputDestination(BaseModel):
    """Where the pipeline's outputs land on its next run."""

    output_folder_id: Optional[uuid.UUID] = Field(
        description="The folder the pipeline names. Null follows the pipeline's own folder."
    )
    folder_id: Optional[uuid.UUID] = Field(
        description="The folder outputs land in now. Null is the project root."
    )
    follows_pipeline: bool
    chosen_unavailable: bool = Field(
        description="The named folder is trashed or private, so outputs use the pipeline folder."
    )
    steps: list[StepOutputDestination] = Field(
        default_factory=list,
        description="Every step that creates outputs, with where its new outputs land.",
    )
