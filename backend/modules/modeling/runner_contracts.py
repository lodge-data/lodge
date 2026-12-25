"""Contracts for self-hosted runner administration and the runner protocol."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    computed_field,
    field_validator,
    model_validator,
)

from backend.models.base import utcnow
from backend.models.modeling.runners import MAX_RUNNER_LABELS, RUNNER_LABEL_PATTERN
from backend.modules.modeling.evaluation_contracts import EvaluationExamples
from backend.modules.modeling.runner_inference_contracts import RunnerInferenceCapability
from backend.modules.modeling.runner_registry import online_since
from backend.modules.modeling.tracking_contracts import MAX_POINTS_PER_BATCH, MetricPoint

OUTPUT_NAME_PATTERN = RUNNER_LABEL_PATTERN
PHASE_PATTERN = RUNNER_LABEL_PATTERN
SHA256_PATTERN = r"^[0-9a-f]{64}$"


def _valid_labels(labels: list[str]) -> list[str]:
    for label in labels:
        if not re.fullmatch(RUNNER_LABEL_PATTERN, label):
            raise ValueError(f"Invalid runner label {label!r}")
    if len(labels) != len(set(labels)):
        raise ValueError("labels must be unique")
    return labels


class ModelComputeRunnerCreate(BaseModel):
    name: str = Field(pattern=RUNNER_LABEL_PATTERN)
    labels: list[str] = Field(min_length=1, max_length=MAX_RUNNER_LABELS)

    @field_validator("labels")
    @classmethod
    def _validate_labels(cls, labels: list[str]) -> list[str]:
        return _valid_labels(labels)


class ModelComputeRunnerRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID | None
    name: str
    labels: list[str]
    token_prefix: str
    enabled: bool
    last_seen_at: datetime | None
    last_seen_version: str | None
    created_by: uuid.UUID
    created_at: datetime
    disabled_at: datetime | None

    model_config = {"from_attributes": True}

    @computed_field  # type: ignore[prop-decorator]
    @property
    def online(self) -> bool:
        return bool(
            self.enabled
            and self.last_seen_at is not None
            and self.last_seen_at >= online_since(utcnow())
        )


class ModelComputeRunnerIssued(ModelComputeRunnerRead):
    """The registration or rotation response: the only time the token is shown."""

    token: str


class RunnerClaimRequest(BaseModel):
    available: StrictBool = True
    labels: list[str] = Field(min_length=1, max_length=MAX_RUNNER_LABELS)
    runner_version: str = Field(min_length=1, max_length=64)
    inference_capabilities: list[RunnerInferenceCapability] = Field(
        default_factory=list, max_length=16
    )

    @field_validator("labels")
    @classmethod
    def _validate_labels(cls, labels: list[str]) -> list[str]:
        return _valid_labels(labels)


class RunnerClaimResponse(BaseModel):
    run_id: uuid.UUID
    lease_token: str
    lease_expires_at: datetime
    heartbeat_interval_seconds: int
    manifest: dict[str, Any]


class RunnerProgress(BaseModel):
    message: str | None = Field(default=None, max_length=2_000)
    percent: float | None = Field(default=None, ge=0, le=100)


class RunnerHeartbeat(BaseModel):
    lease_token: str = Field(min_length=1, max_length=128)
    phase: str = Field(pattern=PHASE_PATTERN)
    progress: RunnerProgress = Field(default_factory=RunnerProgress)


class RunnerMetrics(BaseModel):
    """Per-step metric values a runner reports for the run it holds."""

    lease_token: str = Field(min_length=1, max_length=128)
    points: list[MetricPoint] = Field(min_length=1, max_length=MAX_POINTS_PER_BATCH)


class RunnerMetricsRead(BaseModel):
    accepted: int


class RunnerHeartbeatResponse(BaseModel):
    cancel_requested: bool
    lease_expires_at: datetime


class RunnerOutputRead(BaseModel):
    name: str
    sha256: str
    size_bytes: int


class RunnerPredictionsManifest(BaseModel):
    filename: str = Field(pattern=OUTPUT_NAME_PATTERN)
    sha256: str = Field(pattern=SHA256_PATTERN)
    size_bytes: int = Field(ge=0)
    row_count: int = Field(ge=0)
    columns: list[str] = Field(min_length=1, max_length=10_000)


MetricValue = StrictInt | Annotated[StrictFloat, Field(allow_inf_nan=False)]
MAX_METRICS = 500
MAX_BUNDLE_PARTS = 256


class RunnerBundlePart(BaseModel):
    filename: str = Field(pattern=OUTPUT_NAME_PATTERN)
    sha256: str = Field(pattern=SHA256_PATTERN)
    size_bytes: int = Field(ge=1)


class RunnerBundleManifest(BaseModel):
    """The model bundle a training run produced: a complete bundle, code and weights.

    One upload is limited to the request body limit, so the runner sends the bundle in order
    as parts and reports the whole bundle's SHA-256 and size.
    """

    filename: str = Field(pattern=OUTPUT_NAME_PATTERN)
    sha256: str = Field(pattern=SHA256_PATTERN)
    size_bytes: int = Field(ge=1)
    parts: list[RunnerBundlePart] = Field(min_length=1, max_length=MAX_BUNDLE_PARTS)

    @model_validator(mode="after")
    def _parts_add_up(self) -> "RunnerBundleManifest":
        if sum(part.size_bytes for part in self.parts) != self.size_bytes:
            raise ValueError("bundle parts do not add up to the bundle's size")
        if len({part.filename for part in self.parts}) != len(self.parts):
            raise ValueError("bundle part names must be unique")
        return self


class RunnerResultManifest(BaseModel):
    """What a self-hosted runner reports when a run succeeds.

    Batch prediction reports its predictions table, evaluation its metrics, and
    training the new bundle (with the metrics it measured, when it measured any).
    """

    schema_version: Literal[1]
    status: Literal["succeeded"]
    run_id: uuid.UUID
    model_id: uuid.UUID
    run_kind: Literal["batch_predict", "evaluate", "train"]
    predictions: RunnerPredictionsManifest | None = None
    evaluation: EvaluationExamples | None = None
    metrics: dict[Annotated[str, Field(min_length=1, max_length=128)], MetricValue] | None = Field(
        default=None, max_length=MAX_METRICS
    )
    bundle: RunnerBundleManifest | None = None

    @model_validator(mode="after")
    def _matches_run_kind(self) -> "RunnerResultManifest":
        wanted = {
            "batch_predict": {"predictions"},
            "evaluate": {"metrics"},
            "train": {"bundle"},
        }[self.run_kind]
        reported = {
            name
            for name in ("predictions", "metrics", "bundle", "evaluation")
            if getattr(self, name) is not None
        }
        optional = {"train": {"metrics"}, "evaluate": {"predictions", "evaluation"}}
        allowed = wanted | optional.get(self.run_kind, set())
        if not wanted <= reported or not reported <= allowed:
            raise ValueError(
                f"A {self.run_kind} result reports {sorted(wanted)}"
                + (" and optionally metrics" if self.run_kind == "train" else "")
                + f", not {sorted(reported)}"
            )
        if self.run_kind == "evaluate":
            if (self.predictions is None) != (self.evaluation is None):
                raise ValueError(
                    "Evaluation examples require both predictions and evaluation mappings"
                )
            if self.evaluation is not None and self.predictions is not None:
                self.evaluation.validate_columns(self.predictions.columns)
        if self.metrics is not None and not self.metrics:
            raise ValueError("metrics must not be empty")
        return self


class RunnerCompletion(BaseModel):
    lease_token: str = Field(min_length=1, max_length=128)
    status: Literal["succeeded", "failed", "cancelled"]
    result_manifest: RunnerResultManifest | None = None
    error_message: str | None = Field(default=None, max_length=20_000)

    @model_validator(mode="after")
    def _validate_outcome(self) -> "RunnerCompletion":
        if self.status == "succeeded" and self.result_manifest is None:
            raise ValueError("A succeeded run must report its result manifest")
        if self.status != "succeeded" and self.result_manifest is not None:
            raise ValueError("Only a succeeded run reports a result manifest")
        return self


class RunnerCompletionRead(BaseModel):
    status: Literal["accepted"] = "accepted"


__all__ = [
    "OUTPUT_NAME_PATTERN",
    "ModelComputeRunnerCreate",
    "ModelComputeRunnerIssued",
    "ModelComputeRunnerRead",
    "RunnerBundleManifest",
    "RunnerBundlePart",
    "RunnerClaimRequest",
    "RunnerClaimResponse",
    "RunnerCompletion",
    "RunnerCompletionRead",
    "RunnerHeartbeat",
    "RunnerHeartbeatResponse",
    "RunnerMetrics",
    "RunnerMetricsRead",
    "RunnerOutputRead",
    "RunnerPredictionsManifest",
    "RunnerProgress",
    "RunnerResultManifest",
]
