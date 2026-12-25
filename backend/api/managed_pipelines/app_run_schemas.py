"""The app-facing pipeline execution contract, without authoring configuration."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel


class AppPipelineTriggerRead(BaseModel):
    definition_id: uuid.UUID
    trigger_key: str
    name: str
    input_schema: dict[str, Any]


class AppPipelineNodeProgress(BaseModel):
    """Live progress of a running step that runs a model, read from the model run itself."""

    #: Where the model run is in its lifecycle, for example ``awaiting_runner``.
    phase: str | None
    #: The runner's own stage name while it works, for example ``vision``.
    stage: str | None
    percent: float | None
    message: str | None
    updated_at: datetime


class AppPipelineNodeRead(BaseModel):
    name: str
    status: str
    started_at: datetime | None = None
    progress: AppPipelineNodeProgress | None = None


class AppPipelineRunRead(BaseModel):
    id: uuid.UUID
    definition_id: uuid.UUID
    status: str
    error: str | None
    cancel_requested: bool
    nodes: list[AppPipelineNodeRead]
    #: The trigger inputs this caller submitted, so an app can show which item a run is for.
    inputs: dict[str, Any] | None
    created_at: datetime


class AppPipelineCancelRead(BaseModel):
    status: str
