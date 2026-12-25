"""Validated HTTP and service contracts for the model lifecycle."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import (
    BaseModel,
    Field,
    ValidationInfo,
    computed_field,
    field_validator,
    model_validator,
)

from backend.models.modeling.runners import RUNNER_LABEL_PATTERN

#: Run parameters travel in every run's runner manifest; keep them small.
MAX_RUN_PARAMETERS_BYTES = 16 * 1024


def check_run_parameters(value: dict[str, Any]) -> dict[str, Any]:
    """Run parameters must be plain JSON (no NaN) and at most 16 KiB encoded."""
    try:
        encoded = json.dumps(value, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("run parameters must be plain JSON values") from exc
    # ASCII-escaped by default, so the string length is the byte length.
    if len(encoded) > MAX_RUN_PARAMETERS_BYTES:
        raise ValueError(f"run parameters exceed {MAX_RUN_PARAMETERS_BYTES} bytes")
    return value


#: A self-hosted profile's environment names the runner label that executes it.
RUNNER_LABEL_ENVIRONMENT_PREFIX = "runner-label:"


def runner_label_of(environment_id: str) -> str:
    return environment_id.removeprefix(RUNNER_LABEL_ENVIRONMENT_PREFIX)


def environment_for(label: str) -> str:
    return f"{RUNNER_LABEL_ENVIRONMENT_PREFIX}{label}"


#: A self-hosted profile runs the approved model version's own uploaded bundle.
MODEL_VERSION_ARTIFACT_CODE_ID = "model-version-artifact"


class ModelAssetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    description: str | None = Field(default=None, max_length=20_000)
    task_type: Literal["classification", "regression", "video_events"]
    training_table_id: uuid.UUID | None = None
    training_transaction_id: uuid.UUID | None = None
    target_column: str | None = Field(default=None, min_length=1, max_length=256)
    entity_key_column: str | None = Field(default=None, max_length=256)
    event_time_column: str | None = Field(default=None, max_length=256)
    training_spec: dict[str, Any] = Field(default_factory=dict)
    release_policy: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name", "target_column", "entity_key_column", "event_time_column")
    @classmethod
    def _strip_nonempty(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("value must not be blank")
        return stripped

    @model_validator(mode="after")
    def _validate_task_inputs(self) -> "ModelAssetCreate":
        if self.task_type == "video_events":
            tabular = (
                self.training_table_id,
                self.training_transaction_id,
                self.target_column,
                self.entity_key_column,
                self.event_time_column,
            )
            if any(value is not None for value in tabular) or self.training_spec:
                raise ValueError(
                    "A video events model runs an uploaded code bundle; it takes no "
                    "training table, columns, or training settings"
                )
        elif (
            self.training_table_id is None
            or self.training_transaction_id is None
            or self.target_column is None
        ):
            raise ValueError(
                f"A {self.task_type} model requires training_table_id, "
                "training_transaction_id, and target_column"
            )
        return self


class ModelAssetRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID | None
    project_id: uuid.UUID
    project_branch_id: uuid.UUID | None
    name: str
    description: str | None
    task_type: str
    target_column: str | None
    entity_key_column: str | None
    event_time_column: str | None
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    training_spec: dict[str, Any]
    release_policy: dict[str, Any]
    config_version: int
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ModelInputBinding(BaseModel):
    """One admitted input: a table snapshot, or (for a video events model) a project video."""

    role: Literal["train", "evaluation", "prediction", "context"]
    kind: Literal["datatable", "video"] = "datatable"
    table_id: uuid.UUID | None = None
    transaction_id: uuid.UUID | None = None
    video_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _validate_kind(self) -> "ModelInputBinding":
        if self.kind == "video":
            if (
                self.video_id is None
                or self.table_id is not None
                or self.transaction_id is not None
            ):
                raise ValueError("A video input names video_id only")
            if self.role == "context":
                raise ValueError("The context input is a table, not a video")
        elif self.table_id is None or self.transaction_id is None or self.video_id is not None:
            raise ValueError("A table input names table_id and transaction_id only")
        return self


class ModelRunCreate(BaseModel):
    run_kind: Literal["train", "evaluate", "batch_predict"]
    compute_profile_id: uuid.UUID | None = None
    requested_instances: int = Field(default=1, ge=1, le=64)
    max_runtime_seconds: int = Field(ge=60, le=604_800)
    inputs: list[ModelInputBinding] = Field(min_length=1, max_length=8)
    source_model_version_id: uuid.UUID | None = None
    #: Run the model's draft source (at this revision) laid over ``source_model_version_id``.
    source_draft_revision: int | None = Field(default=None, ge=1)
    parameters: dict[str, Any] = Field(default_factory=dict)

    @field_validator("parameters")
    @classmethod
    def _plain_bounded_parameters(cls, value: dict[str, Any]) -> dict[str, Any]:
        return check_run_parameters(value)

    @model_validator(mode="after")
    def _validate_run_shape(self) -> "ModelRunCreate":
        roles = [binding.role for binding in self.inputs]
        if len(roles) != len(set(roles)):
            raise ValueError("each input role may be bound only once")
        required_role = {
            "train": "train",
            "evaluate": "evaluation",
            "batch_predict": "prediction",
        }[self.run_kind]
        if required_role not in roles:
            raise ValueError(f"{self.run_kind} requires a {required_role} input")
        if self.run_kind != "train" and self.source_model_version_id is None:
            raise ValueError(f"{self.run_kind} requires source_model_version_id")
        if self.source_draft_revision is not None:
            if self.run_kind == "batch_predict":
                raise ValueError(
                    "A draft run evaluates or trains. Build the draft into a version to predict."
                )
            if self.source_model_version_id is None:
                raise ValueError("A draft run requires source_model_version_id")
        return self


class ModelRunRead(BaseModel):
    id: uuid.UUID
    model_id: uuid.UUID
    project_id: uuid.UUID
    project_branch_id: uuid.UUID | None
    run_kind: str
    status: str
    phase: str
    progress: dict[str, Any]
    compute_profile_id: uuid.UUID
    requested_instances: int
    max_runtime_seconds: int
    provider: str
    provider_job_id: str | None
    input_bindings: list[dict[str, Any]]
    source_model_version_id: uuid.UUID | None
    output_model_version_id: uuid.UUID | None
    output_datatable_id: uuid.UUID | None
    reserved_cost_microusd: int
    accrued_cost_microusd: int
    actual_cost_microusd: int | None
    cost_currency: str
    cost_reconciliation_status: str
    cost_reconciliation_attempts: int
    cost_reconciled_at: datetime | None
    admitted_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    cancel_requested_at: datetime | None
    terminal_error_code: str | None
    terminal_error_message: str | None
    result_summary: dict[str, Any] | None = None
    #: Set when the run executed the model's draft source over its version, not the version itself.
    source_draft_revision: int | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ModelVersionRead(BaseModel):
    id: uuid.UUID
    model_id: uuid.UUID
    project_id: uuid.UUID
    project_branch_id: uuid.UUID | None
    version: int
    state: str
    runtime_kind: str
    source_kind: Literal["training_run", "managed_import", "uploaded_artifact"] = "training_run"
    training_run_id: uuid.UUID | None
    artifact_sha256: str
    artifact_size_bytes: int
    manifest_sha256: str
    environment_lock_sha256: str | None
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    metrics_summary: dict[str, Any]
    training_summary: dict[str, Any] = Field(default_factory=dict)
    created_by: uuid.UUID
    approved_by: uuid.UUID | None
    approval_evaluation_run_id: uuid.UUID | None
    approved_at: datetime | None
    approval_note: str | None = None
    retired_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


class ModelPipelineStepRead(BaseModel):
    """A pipeline Predict step that runs a version of the model."""

    definition_id: uuid.UUID
    definition_name: str
    node_key: str
    display_name: str | None
    model_version_id: uuid.UUID
    version: int


class ModelVersionPipelineSwitch(BaseModel):
    """The pipelines whose Predict steps should run this (approved) version."""

    definition_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)

    @field_validator("definition_ids")
    @classmethod
    def _unique(cls, value: list[uuid.UUID]) -> list[uuid.UUID]:
        if len(set(value)) != len(value):
            raise ValueError("each pipeline may be named once")
        return value


class ModelVersionApproval(BaseModel):
    """A trained version is approved on its independent evaluation. An uploaded bundle is
    approved on an evaluation too when one was run, otherwise its approver records why it is
    fit to run."""

    evaluation_run_id: uuid.UUID | None = None
    note: str | None = Field(default=None, max_length=4_000)

    @field_validator("note")
    @classmethod
    def _strip_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @model_validator(mode="after")
    def _require_evidence(self) -> "ModelVersionApproval":
        if self.evaluation_run_id is None and self.note is None:
            raise ValueError("Approval requires an evaluation run or an approval note")
        return self


class ModelVersionArtifactCreate(BaseModel):
    """Register a candidate version from a code bundle uploaded as a project file."""

    file_id: uuid.UUID


class ModelReleaseCreate(BaseModel):
    model_version_id: uuid.UUID
    channel: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9_-]*$")


class ModelReleaseRead(BaseModel):
    id: uuid.UUID
    model_id: uuid.UUID
    project_id: uuid.UUID
    model_version_id: uuid.UUID
    channel: str
    released_by: uuid.UUID
    released_at: datetime
    superseded_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


class ModelComputeProfileCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    display_name: str = Field(min_length=1, max_length=256)
    provider: Literal["azure_ml_serverless", "self_hosted"] = "azure_ml_serverless"
    region: str = Field(min_length=1, max_length=64)
    instance_type: str = Field(min_length=1, max_length=128)
    quota_name: str = Field(min_length=1, max_length=256)
    cores_per_instance: int = Field(ge=1, le=1024)
    tier: Literal["standard", "spot"] = "standard"
    gpu_count_per_instance: int = Field(default=0, ge=0, le=8)
    max_instances: int = Field(default=1, ge=1, le=64)
    max_runtime_seconds: int = Field(default=3600, ge=60, le=604_800)
    hourly_rate_microusd: int = Field(gt=0)
    environment_id: str = Field(min_length=1, max_length=2048)
    code_id: str = Field(min_length=1, max_length=2048)
    runner_kind: Literal["builtin_tabular", "approved_custom"] = "builtin_tabular"
    runner_module: str = Field(
        default="lodge_model_runner",
        min_length=1,
        max_length=256,
        pattern=r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$",
    )

    @field_validator("region", "instance_type", "quota_name", "display_name")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("value must not be blank")
        return stripped

    @field_validator("environment_id", "code_id")
    @classmethod
    def _require_immutable_azure_asset(cls, value: str, info: ValidationInfo) -> str:
        if info.data.get("provider") == "self_hosted":
            return value.strip()
        lowered = value.strip().lower()
        versioned = (
            lowered.startswith("azureml:") and lowered.count(":") >= 2
        ) or "/versions/" in lowered
        if not versioned or lowered.endswith((":latest", "@latest", "/versions/latest")):
            raise ValueError("Azure ML code and environment assets must name an immutable version")
        return value.strip()

    @model_validator(mode="after")
    def _validate_runner_contract(self) -> "ModelComputeProfileCreate":
        if self.provider == "self_hosted":
            label = runner_label_of(self.environment_id)
            if not self.environment_id.startswith(RUNNER_LABEL_ENVIRONMENT_PREFIX) or not (
                re.fullmatch(RUNNER_LABEL_PATTERN, label)
            ):
                raise ValueError(
                    "A self-hosted profile's environment_id must be runner-label:<label> "
                    "(lowercase letters, digits, '.', '_' or '-')"
                )
            if self.code_id != MODEL_VERSION_ARTIFACT_CODE_ID:
                raise ValueError(
                    f"A self-hosted profile's code_id must be {MODEL_VERSION_ARTIFACT_CODE_ID}: "
                    "it runs the approved model version's own bundle"
                )
            if self.runner_kind != "approved_custom":
                raise ValueError("A self-hosted profile requires runner_kind approved_custom")
            if self.tier != "standard":
                raise ValueError("A self-hosted profile has no spot tier")
            return self
        if self.runner_kind == "builtin_tabular":
            if self.runner_module != "lodge_model_runner":
                raise ValueError("builtin_tabular must use lodge_model_runner")
            if self.gpu_count_per_instance:
                raise ValueError("GPU profiles require an approved_custom runner")
        return self


class ModelComputeProfileRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID | None
    name: str
    display_name: str
    provider: str
    region: str
    instance_type: str
    quota_name: str
    cores_per_instance: int
    tier: str
    gpu_count_per_instance: int
    max_instances: int
    max_runtime_seconds: int
    hourly_rate_microusd: int
    environment_id: str
    code_id: str
    runner_kind: str
    runner_module: str
    enabled: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}

    @computed_field  # type: ignore[prop-decorator]
    @property
    def runner_label(self) -> str | None:
        return runner_label_of(self.environment_id) if self.provider == "self_hosted" else None


#: Profiles one compute policy may allow.
MAX_POLICY_PROFILES = 128


class ModelComputePolicyUpsert(BaseModel):
    project_id: uuid.UUID | None = None
    monthly_budget_microusd: int = Field(ge=0)
    per_run_limit_microusd: int = Field(ge=0)
    max_concurrent_runs: int = Field(default=1, ge=1, le=1024)
    max_concurrent_gpu_runs: int = Field(default=0, ge=0, le=1024)
    allowed_profile_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_POLICY_PROFILES)
    allowed_regions: list[str] = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def _validate_gpu_limit(self) -> "ModelComputePolicyUpsert":
        if self.max_concurrent_gpu_runs > self.max_concurrent_runs:
            raise ValueError("max_concurrent_gpu_runs cannot exceed max_concurrent_runs")
        if len(self.allowed_profile_ids) != len(set(self.allowed_profile_ids)):
            raise ValueError("allowed_profile_ids contains duplicates")
        normalized = [region.strip().lower() for region in self.allowed_regions]
        if any(not region for region in normalized):
            raise ValueError("allowed_regions contains a blank region")
        if len(normalized) != len(set(normalized)):
            raise ValueError("allowed_regions contains duplicates")
        self.allowed_regions = normalized
        return self


class ModelComputePolicyRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID | None
    project_id: uuid.UUID | None
    monthly_budget_microusd: int
    per_run_limit_microusd: int
    max_concurrent_runs: int
    max_concurrent_gpu_runs: int
    allowed_profile_ids: list[str]
    allowed_regions: list[str]
    enabled: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ModelComputeOptionRead(BaseModel):
    """Customer-safe execution shape admitted by the effective policy."""

    id: uuid.UUID
    display_name: str
    provider: str
    region: str
    instance_type: str
    tier: str
    gpu_count_per_instance: int
    runner_kind: str
    code_id: str
    environment_id: str
    max_instances: int
    max_runtime_seconds: int
    hourly_rate_microusd: int
    quota_name: str
    cores_per_instance: int
    capacity_check: Literal["at_submission"] = "at_submission"
    #: For a self-hosted profile: its runner label and how many enabled runners
    #: with that label checked in recently. None for Azure profiles.
    runner_label: str | None = None
    runners_online: int | None = None


class ModelComputeCapacityRead(BaseModel):
    """Current Lodge-side budget and concurrency headroom for a project."""

    policy_id: uuid.UUID
    policy_scope: Literal["project", "tenant"]
    month_start: datetime
    monthly_budget_microusd: int
    monthly_committed_microusd: int
    monthly_remaining_microusd: int
    per_run_limit_microusd: int
    active_runs: int
    max_concurrent_runs: int
    active_gpu_runs: int
    max_concurrent_gpu_runs: int
    profiles: list[ModelComputeOptionRead]
