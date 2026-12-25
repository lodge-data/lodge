"""Pydantic request and response schemas for managed pipelines."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import computed_field, field_validator, model_validator
from sqlmodel import Field, SQLModel

from backend.core.jobs.failure_codes import ERROR_CODE_KEY, known_failure_code


class ManagedPipelineRunEventRead(SQLModel):
    id: uuid.UUID
    run_id: uuid.UUID
    project_id: uuid.UUID
    node_key: Optional[str]
    kind: str
    payload: dict[str, Any]
    emitted_at: datetime


class ManagedPipelineDependencySpec(SQLModel):
    node_key: str = Field(min_length=1, max_length=128)
    required: bool = True
    on_failure: str = Field(default="stop_downstream", max_length=64)
    include_upstream: bool = False

    @field_validator("node_key", "on_failure")
    @classmethod
    def _strip_non_empty(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("value must not be empty")
        return trimmed


class ManagedPipelineNodeSpec(SQLModel):
    node_key: str = Field(min_length=1, max_length=128)
    node_type: str = Field(min_length=1, max_length=64)
    display_name: Optional[str] = Field(default=None, max_length=256)
    config: dict[str, Any] = Field(default_factory=dict)
    dependencies: list[ManagedPipelineDependencySpec] = Field(default_factory=list)
    position: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True

    @field_validator("node_key", "node_type")
    @classmethod
    def _strip_non_empty(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("value must not be empty")
        return trimmed


class ManagedPipelineTriggerSpec(SQLModel):
    trigger_key: str = Field(min_length=1, max_length=128)
    trigger_type: str = Field(min_length=1, max_length=64)
    display_name: Optional[str] = Field(default=None, max_length=256)
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    next_fire_at: Optional[datetime] = None

    @field_validator("trigger_key", "trigger_type")
    @classmethod
    def _strip_non_empty(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("value must not be empty")
        return trimmed


class ManagedPipelineDefinitionCreate(SQLModel):
    project_id: uuid.UUID
    name: str = Field(min_length=1, max_length=256)
    description: Optional[str] = Field(default=None, max_length=4096)
    triggers_enabled: bool = True
    workspace_kind: Optional[str] = Field(default=None, max_length=64)
    owner_id: Optional[uuid.UUID] = None
    output_folder_id: Optional[uuid.UUID] = None
    retry_policy: dict[str, Any] = Field(default_factory=dict)
    freshness_policy: dict[str, Any] = Field(default_factory=dict)
    test_scenarios: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    nodes: list[ManagedPipelineNodeSpec] = Field(default_factory=list)
    triggers: list[ManagedPipelineTriggerSpec] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _strip_non_empty(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("value must not be empty")
        return trimmed

    @field_validator("workspace_kind")
    @classmethod
    def _validate_workspace_kind(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            return None
        if trimmed != "workflow_automation":
            raise ValueError("workspace_kind must be workflow_automation")
        return trimmed

    @field_validator("test_scenarios")
    @classmethod
    def _validate_test_scenarios(cls, value: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return _validated_test_scenarios(value)


class ManagedPipelineDefinitionUpdate(SQLModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=256)
    description: Optional[str] = Field(default=None, max_length=4096)
    workspace_kind: Optional[str] = Field(default=None, max_length=64)
    owner_id: Optional[uuid.UUID] = None
    # Explicit null puts outputs back beside the pipeline.
    output_folder_id: Optional[uuid.UUID] = None
    retry_policy: Optional[dict[str, Any]] = None
    freshness_policy: Optional[dict[str, Any]] = None
    test_scenarios: Optional[list[dict[str, Any]]] = Field(default=None, max_length=50)
    nodes: Optional[list[ManagedPipelineNodeSpec]] = None
    triggers: Optional[list[ManagedPipelineTriggerSpec]] = None

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("name must not be empty")
        return trimmed

    @field_validator("workspace_kind")
    @classmethod
    def _validate_workspace_kind(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            return None
        if trimmed != "workflow_automation":
            raise ValueError("workspace_kind must be workflow_automation")
        return trimmed

    @field_validator("test_scenarios")
    @classmethod
    def _validate_optional_test_scenarios(
        cls, value: Optional[list[dict[str, Any]]]
    ) -> Optional[list[dict[str, Any]]]:
        return None if value is None else _validated_test_scenarios(value)


# A fixture is a hand-authored test input, not a data load. Defined here, with
# the validator that enforces them, so the runtime cannot drift from the bound.
MAX_FIXTURE_NODES = 50
MAX_FIXTURE_ROWS = 500


def _validated_test_scenarios(value: list[dict[str, Any]]) -> list[dict[str, Any]]:
    scenario_ids: set[str] = set()
    for scenario in value:
        scenario_id = str(scenario.get("id") or "").strip()
        name = str(scenario.get("name") or "").strip()
        assertions = scenario.get("assertions")
        if not scenario_id or not name or not isinstance(scenario.get("trigger_payload"), dict):
            raise ValueError("each test scenario requires id, name, and trigger_payload")
        if len(scenario_id) > 128 or len(name) > 256:
            raise ValueError("test scenario id or name is too long")
        if scenario_id in scenario_ids:
            raise ValueError(f"duplicate test scenario id: {scenario_id}")
        if not isinstance(assertions, list) or not assertions:
            raise ValueError(f"test scenario {scenario_id!r} requires assertions")
        if len(assertions) > 100:
            raise ValueError(f"test scenario {scenario_id!r} has too many assertions")
        scenario_ids.add(scenario_id)
        assertion_ids: set[str] = set()
        for assertion in assertions:
            if not isinstance(assertion, dict):
                raise ValueError("test assertions must be objects")
            assertion_id = str(assertion.get("id") or "").strip()
            if not assertion_id or assertion_id in assertion_ids:
                raise ValueError(f"test scenario {scenario_id!r} has invalid assertion ids")
            if (
                not str(assertion.get("label") or "").strip()
                or not str(assertion.get("node_key") or "").strip()
            ):
                raise ValueError("test assertions require label and node_key")
            if (
                len(assertion_id) > 128
                or len(str(assertion.get("label"))) > 256
                or len(str(assertion.get("node_key"))) > 128
            ):
                raise ValueError("test assertion id, label, or node_key is too long")
            metric = assertion.get("metric")
            operator = assertion.get("operator")
            expected = assertion.get("expected")
            if metric not in {
                "status",
                "row_count",
                "operation_runs",
                "output_count",
            } or operator not in {"equals", "at_least", "at_most"}:
                raise ValueError("test assertion metric or operator is unsupported")
            if metric == "status" and (operator != "equals" or not isinstance(expected, str)):
                raise ValueError("status assertions require a string equals expectation")
            if metric != "status" and (
                not isinstance(expected, (int, float)) or isinstance(expected, bool)
            ):
                raise ValueError("count assertions require a numeric expectation")
            assertion_ids.add(assertion_id)
        _validate_scenario_node_fixtures(scenario.get("node_fixtures"), scenario_id=scenario_id)
    return value


def _validate_scenario_node_fixtures(fixtures: Any, *, scenario_id: str) -> None:
    """Shape-check mocked node outputs.

    Only structure is checked here. Whether the rows actually satisfy the
    nodes downstream, and whether the role reaches a consumer, is decided at
    run time against the live typed contracts and the real graph (see
    ``managed_pipelines.node_fixtures``), because that depends on the graph,
    not on the scenario alone.
    """
    if fixtures is None:
        return
    if not isinstance(fixtures, dict):
        raise ValueError(f"test scenario {scenario_id!r} node_fixtures must be an object")
    if len(fixtures) > MAX_FIXTURE_NODES:
        raise ValueError(f"test scenario {scenario_id!r} has too many node fixtures")
    for node_key, fixture in fixtures.items():
        if not str(node_key or "").strip() or len(str(node_key)) > 128:
            raise ValueError(f"test scenario {scenario_id!r} has an invalid fixture node_key")
        if not isinstance(fixture, dict):
            raise ValueError(
                f"test scenario {scenario_id!r} fixture for {node_key!r} must be an object"
            )
        asset_id = str(fixture.get("asset_id") or "").strip()
        rows = fixture.get("rows")
        if asset_id and rows is None:
            # A mock standing in for a materialized table reference carries
            # its rows by reference; consumers hydrate the stored table.
            continue
        if not isinstance(rows, list):
            raise ValueError(
                f"test scenario {scenario_id!r} fixture for {node_key!r} requires a rows "
                "list (use [] for a step that emits no rows, or asset_id to reference a "
                "stored table)"
            )
        if len(rows) > MAX_FIXTURE_ROWS:
            raise ValueError(
                f"test scenario {scenario_id!r} fixture for {node_key!r} has too many rows"
            )
        if any(not isinstance(row, dict) for row in rows):
            raise ValueError(
                f"test scenario {scenario_id!r} fixture for {node_key!r} rows must be objects"
            )


class ManagedPipelineNodeRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    definition_id: uuid.UUID
    project_id: uuid.UUID
    node_key: str
    node_type: str
    display_name: str
    config: dict[str, Any]
    dependencies: list[dict[str, Any]]
    position: dict[str, Any]
    enabled: bool
    created_at: datetime
    updated_at: datetime


class ManagedPipelineTriggerRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    definition_id: uuid.UUID
    project_id: uuid.UUID
    trigger_key: str
    trigger_type: str
    display_name: str
    config: dict[str, Any]
    enabled: bool
    last_fire_at: Optional[datetime]
    next_fire_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime


class ManagedPipelineDefinitionRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    project_id: uuid.UUID
    name: str
    description: Optional[str]
    triggers_enabled: bool
    workspace_kind: Optional[str]
    owner_id: Optional[uuid.UUID]
    output_folder_id: Optional[uuid.UUID] = None
    active_version: int
    retry_policy: dict[str, Any]
    freshness_policy: dict[str, Any]
    test_scenarios: list[dict[str, Any]]
    created_by: Optional[uuid.UUID]
    updated_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime
    archived_at: Optional[datetime]
    nodes: list[ManagedPipelineNodeRead] = Field(default_factory=list)
    triggers: list[ManagedPipelineTriggerRead] = Field(default_factory=list)


class ManagedPipelineDefinitionVersionRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    definition_id: uuid.UUID
    project_id: uuid.UUID
    version: int
    graph_fingerprint: str
    snapshot: dict[str, Any]
    created_by: Optional[uuid.UUID]
    change_reason: str
    created_at: datetime
    updated_at: datetime


class ManagedPipelineBackfillRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    definition_id: uuid.UUID
    project_id: uuid.UUID
    requested_by: Optional[uuid.UUID]
    status: str
    reason: Optional[str]
    target_node_keys: list[str]
    window_start: Optional[datetime]
    window_end: Optional[datetime]
    input_reset_policy: str
    blast_radius: dict[str, Any]
    run_id: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime


_FAILURE_STATUSES = frozenset({"failed", "blocked"})


class ManagedPipelineRunNodeRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    run_id: uuid.UUID
    definition_id: uuid.UUID
    node_id: Optional[uuid.UUID]
    project_id: uuid.UUID
    node_key: str
    node_type: str
    status: str
    attempt_count: int
    input_fingerprints: dict[str, Any]
    output_assets: list[dict[str, Any]]
    counts: dict[str, Any]
    error_samples: list[dict[str, Any]]
    skipped_reason: Optional[str]
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime
    # Why the step's saved counts, fingerprints, skip reason and error samples
    # are withheld: "inputs_not_verified" (no input receipt), or one of the run
    # reasons below when the whole run is withheld.
    content_withheld_reason: Optional[str] = None
    # The fixable cause of a failed or blocked step (``ai_not_configured``).
    # Read from the latest error sample when the row is loaded. A code names
    # a workspace setting, not input data, so it stays when status
    # projections or withholding clear the samples.
    error_code: Optional[str] = None

    @model_validator(mode="after")
    def _read_failure_code(self) -> "ManagedPipelineRunNodeRead":
        if self.error_code is None and self.status in _FAILURE_STATUSES and self.error_samples:
            self.error_code = known_failure_code(self.error_samples[-1].get(ERROR_CODE_KEY))
        return self


class ManagedPipelineRunRead(SQLModel):
    model_config = {"from_attributes": True}

    # Status projections omit saved content; GET /runs/{id} admits full details.
    details_loaded: bool = True
    content_withheld: bool = False
    # Why the whole run is withheld: "access_refreshing" while access to its
    # tables is being recalculated, "inputs_not_readable" when the reader
    # cannot read content the run saved.
    content_withheld_reason: Optional[str] = None
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    definition_id: uuid.UUID
    project_id: uuid.UUID
    trigger_id: Optional[uuid.UUID]
    project_branch_id: Optional[uuid.UUID]
    run_key: str
    definition_version: int
    trigger_reason: str
    status: str
    actor_id: Optional[uuid.UUID]
    service_identity: Optional[str]
    input_fingerprints: dict[str, Any]
    output_assets: list[dict[str, Any]]
    aggregate_counts: dict[str, Any]
    terminal_error_summary: Optional[str]
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime
    nodes: list[ManagedPipelineRunNodeRead] = Field(default_factory=list)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def error_code(self) -> Optional[str]:
        """The fixable cause of a failed or blocked run, from its steps."""
        if self.status not in _FAILURE_STATUSES:
            return None
        return next(
            (
                node.error_code
                for node in self.nodes
                if node.status == self.status and node.error_code is not None
            ),
            None,
        )
