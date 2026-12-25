"""Value sets for the model lifecycle tables and their CHECK constraints."""

from __future__ import annotations

from enum import StrEnum


class ModelTaskType(StrEnum):
    CLASSIFICATION = "classification"
    REGRESSION = "regression"
    VIDEO_EVENTS = "video_events"


class ModelRunKind(StrEnum):
    TRAIN = "train"
    EVALUATE = "evaluate"
    BATCH_PREDICT = "batch_predict"


class ModelRunStatus(StrEnum):
    QUEUED = "queued"
    PROVISIONING = "provisioning"
    RUNNING = "running"
    CANCELLING = "cancelling"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ModelVersionState(StrEnum):
    CANDIDATE = "candidate"
    APPROVED = "approved"
    RETIRED = "retired"


class ModelVersionSource(StrEnum):
    TRAINING_RUN = "training_run"
    MANAGED_IMPORT = "managed_import"
    UPLOADED_ARTIFACT = "uploaded_artifact"


class ModelComputeProvider(StrEnum):
    AZURE_ML_SERVERLESS = "azure_ml_serverless"
    SELF_HOSTED = "self_hosted"


class ModelComputeTier(StrEnum):
    STANDARD = "standard"
    SPOT = "spot"


__all__ = [
    "ModelComputeProvider",
    "ModelComputeTier",
    "ModelRunKind",
    "ModelRunStatus",
    "ModelTaskType",
    "ModelVersionSource",
    "ModelVersionState",
]
