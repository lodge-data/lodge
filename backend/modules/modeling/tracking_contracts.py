"""Request and response shapes for run metric logging and model datasets."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, Field

from backend.modules.modeling.contracts import ModelRunRead

METRIC_NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_./@:-]{0,127}$"
MAX_POINTS_PER_BATCH = 1_000
MAX_POINTS_PER_RUN = 200_000
MAX_COMPARED_RUNS = 8
#: Largest step a client can log: the integer range a JSON number carries exactly.
MAX_STEP = 2**53 - 1


class MetricPoint(BaseModel):
    name: str = Field(pattern=METRIC_NAME_PATTERN)
    step: int = Field(ge=0, le=MAX_STEP)
    #: Parsed as any float so a diverged run's NaN is refused by name and step in the
    #: service; a schema error would echo the NaN back and fail to serialize.
    value: float


class MetricBatch(BaseModel):
    points: list[MetricPoint] = Field(min_length=1, max_length=MAX_POINTS_PER_BATCH)


class MetricBatchRead(BaseModel):
    accepted: int


class MetricSeriesPoint(BaseModel):
    step: int
    value: float
    logged_at: datetime


class MetricSeries(BaseModel):
    name: str
    points: list[MetricSeriesPoint]


class RunTrackingRead(BaseModel):
    """One run with the metrics it logged and what it reported when it finished."""

    run: ModelRunRead
    #: The parameters the run was admitted with.
    parameters: dict[str, Any]
    #: The run's reported final metrics; older training runs use their output version's metrics.
    summary_metrics: dict[str, Any]
    series: list[MetricSeries]


class ModelRunTrackingRead(BaseModel):
    runs: list[RunTrackingRead]


DatasetRole = Literal["train", "evaluation", "context"]


class ModelDatasetLinkCreate(BaseModel):
    table_id: uuid.UUID
    role: DatasetRole


class ModelDatasetLinkRead(BaseModel):
    id: uuid.UUID
    table_id: uuid.UUID = Field(validation_alias=AliasChoices("table_id", "datatable_id"))
    role: DatasetRole
    created_at: datetime

    model_config = {"from_attributes": True}


class DatasetUseRead(BaseModel):
    """One run that read this table, and the exact snapshot it read."""

    run_id: uuid.UUID
    run_kind: str
    run_status: str
    role: str
    transaction_id: uuid.UUID
    row_count: int | None
    model_version_id: uuid.UUID | None
    created_at: datetime


class ModelDatasetRead(BaseModel):
    table_id: uuid.UUID
    display_name: str
    row_count: int
    #: Roles the model declared this table for, with the link that declares each.
    declared: list[ModelDatasetLinkRead]
    uses: list[DatasetUseRead]


class ModelOutputRead(BaseModel):
    """A table a run produced."""

    table_id: uuid.UUID
    display_name: str
    row_count: int
    run_id: uuid.UUID
    run_kind: str
    #: The model version that produced the table.
    model_version_id: uuid.UUID | None
    created_at: datetime


class ModelDatasetsRead(BaseModel):
    datasets: list[ModelDatasetRead]
    outputs: list[ModelOutputRead]


__all__ = [
    "MAX_COMPARED_RUNS",
    "MAX_POINTS_PER_BATCH",
    "MAX_POINTS_PER_RUN",
    "DatasetUseRead",
    "MetricBatch",
    "MetricBatchRead",
    "MetricPoint",
    "MetricSeries",
    "MetricSeriesPoint",
    "ModelDatasetLinkCreate",
    "ModelDatasetLinkRead",
    "ModelDatasetRead",
    "ModelDatasetsRead",
    "ModelOutputRead",
    "ModelRunTrackingRead",
    "RunTrackingRead",
]
