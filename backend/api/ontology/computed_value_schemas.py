"""Computed property values and their staleness, as the API publishes them."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.api.response_models import IsoTimestamp, SparseResponse

# The SDK generators build an exact tagged union only from closed models.
_CLOSED = ConfigDict(extra="forbid")


class ComputedValueProducer(BaseModel):
    """The run that wrote the value."""

    kind: Literal["operation_run", "pipeline_run"]
    run_id: uuid.UUID
    node_key: str | None
    source_kind: str
    source_id: uuid.UUID


class ComputedValueChangedInput(BaseModel):
    """An input that changed after the run read it.

    The id, name and type are null when the input is gone or the caller may not
    read it.
    """

    entity_id: uuid.UUID | None
    entity_name: str | None
    entity_type: str | None
    change: Literal["properties_changed", "valid_time_changed", "unavailable"]
    properties: list[str]
    restricted_property_count: int = Field(
        description="Changed properties the caller may not read, counted and not named."
    )
    changed_at: IsoTimestamp | None


class ComputedValueOperationRerun(SparseResponse):
    """Create a run of this operation on the target to produce the value again."""

    model_config = _CLOSED

    kind: Literal["operation_run"]
    operation_type_id: uuid.UUID
    operation_type_name: str
    operation_type_label: str
    target_entity_id: uuid.UUID
    parameters: dict[str, Any] | None = Field(
        default=None, description="Present only when the caller may read operation runs."
    )


class ComputedValuePipelineRerun(BaseModel):
    """Start a run of this pipeline to produce the value again."""

    model_config = _CLOSED

    kind: Literal["pipeline_run"]
    definition_id: uuid.UUID
    node_key: str | None


class ComputedValue(BaseModel):
    property_name: str
    computed_at: IsoTimestamp | None
    producer: ComputedValueProducer
    inputs_recorded: bool = Field(
        description="False when the run recorded no inputs, so staleness is unknown."
    )
    input_count: int
    stale: bool
    changed_inputs: list[ComputedValueChangedInput]
    rerun: (
        Annotated[
            ComputedValueOperationRerun | ComputedValuePipelineRerun,
            Field(discriminator="kind"),
        ]
        | None
    ) = Field(description="How to produce the value again, when Lodge still knows.")


class EntityComputedValues(BaseModel):
    """The computed property values of one entity, and which are stale."""

    entity_id: uuid.UUID
    values: list[ComputedValue]
    stale_count: int
