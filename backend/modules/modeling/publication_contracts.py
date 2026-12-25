"""Public discovery and explicit binding contracts; no platform project content."""

import uuid
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class PlatformModelPublicationRead(BaseModel):
    id: uuid.UUID
    name: str
    role: Literal["entity_extractor", "entity_encoder", "resolution_scorer"]
    artifact_sha256: str
    runtime_kind: str
    certification_eligible: bool
    available: bool
    unavailable_reason: str | None
    permitted_serving_profile_ids: list[uuid.UUID]


class PlatformModelPublish(BaseModel):
    qualification_job_id: uuid.UUID | None = None
    deployment_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def require_one_source(self) -> "PlatformModelPublish":
        if (self.qualification_job_id is None) == (self.deployment_id is None):
            raise ValueError("Select exactly one publication source")
        return self


class PlatformModelBind(BaseModel):
    serving_profile_id: uuid.UUID
    make_default_encoder: bool = False
    name: str | None = Field(default=None, min_length=1, max_length=256)


class PlatformModelBindingRead(BaseModel):
    publication_id: uuid.UUID
    model_id: uuid.UUID
    model_version_id: uuid.UUID
    deployment_id: uuid.UUID


class PlatformModelPublicationReceipt(BaseModel):
    id: uuid.UUID
