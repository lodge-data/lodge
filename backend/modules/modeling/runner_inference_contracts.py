"""Exact model identities and fenced results for registered-runner inference."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, StrictBool, model_validator

SHA256 = r"^[0-9a-f]{64}$"


class InferenceIdentity(BaseModel):
    runtime_kind: Literal["lodge_m1_extractor", "lodge_m2_encoder", "lodge_m3_resolver"]
    artifact_sha256: str = Field(pattern=SHA256)
    runtime_identity_sha256: str = Field(pattern=SHA256)
    manifest_sha256: str = Field(pattern=SHA256)
    environment_sha256: str = Field(pattern=SHA256)


class RunnerInferenceCapability(BaseModel):
    identity: InferenceIdentity
    available: StrictBool
    unavailable_reason: Literal["busy", "offline", "identity_invalid"] | None = None
    max_request_rows: int = Field(default=1, ge=1, le=100_000)
    max_request_bytes: int = Field(default=1_048_576, ge=1024, le=104_857_600)

    @model_validator(mode="after")
    def consistent_availability(self) -> "RunnerInferenceCapability":
        if self.available != (self.unavailable_reason is None):
            raise ValueError("available capabilities have no unavailability reason")
        return self


class RunnerInferenceClaim(BaseModel):
    kind: Literal["inference"] = "inference"
    request_id: uuid.UUID
    deployment_id: uuid.UUID
    model_version_id: uuid.UUID
    lease_token: str
    lease_expires_at: datetime
    deadline: datetime
    identity: InferenceIdentity
    input_sha256: str
    rows: list[dict[str, Any]]


class RunnerInferenceCompletion(BaseModel):
    lease_token: str = Field(min_length=1, max_length=128)
    input_sha256: str = Field(pattern=SHA256)
    identity: InferenceIdentity
    outcome: Literal["succeeded", "failed", "unavailable"]
    response: dict[str, Any]


class RunnerInferenceHeartbeat(BaseModel):
    lease_token: str = Field(min_length=1, max_length=128)
