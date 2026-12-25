"""Validate simulator-produced spatial outcomes without projecting them as reality."""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Callable
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.models.file_asset import FileAsset
from backend.modules.object_storage import get_object_storage
from backend.modules.ontology.operations.errors import OperationValidationError

SPATIAL_OUTCOME_SCHEMA = "lodge.spatial-outcome.v1"
SPATIAL_VISUAL_OUTCOME_SCHEMA = "lodge.spatial-outcome.v2"
MAX_ABSOLUTE_POSITION_M = 1_000_000
MAX_VISUAL_NODES = 96
MAX_SENSOR_VIEWS = 32
MAX_CONTACT_EVENTS = 2_048


def spatial_outcome_result(
    result: dict[str, Any],
    *,
    output_files: dict[str, FileAsset],
    read_bytes: Callable[[str], bytes] | None = None,
) -> dict[str, Any]:
    """Resolve an inline or governed-artifact outcome without truncating evidence."""

    inline = result.get("spatial_outcome")
    artifact_name = result.get("spatial_outcome_artifact")
    if inline is not None and artifact_name is not None:
        raise OperationValidationError(
            "external task cannot return both inline and artifact spatial outcomes"
        )
    if artifact_name is None:
        return result
    if not isinstance(artifact_name, str) or not artifact_name:
        raise OperationValidationError("external task spatial outcome artifact name is invalid")
    artifact = output_files.get(artifact_name)
    if artifact is None:
        raise OperationValidationError("external task spatial outcome artifact was not declared")
    if artifact.content_type != "application/json":
        raise OperationValidationError("external task spatial outcome artifact must be JSON")
    try:
        payload = json.loads((read_bytes or get_object_storage().get)(artifact.blob_key))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OperationValidationError(
            "external task spatial outcome artifact contains invalid JSON"
        ) from exc
    if not isinstance(payload, dict):
        raise OperationValidationError("external task spatial outcome artifact must be an object")
    return {"spatial_outcome": payload}


class SpatialOutcomeSample(BaseModel):
    model_config = ConfigDict(extra="forbid")

    offset_seconds: float = Field(ge=0, le=3600)
    position_m: tuple[float, float, float]
    orientation_quaternion_xyzw: tuple[float, float, float, float] | None = None

    @field_validator("offset_seconds")
    @classmethod
    def _finite_offset(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("spatial outcome sample offsets must be finite")
        return value

    @field_validator("position_m", "orientation_quaternion_xyzw")
    @classmethod
    def _finite_vector(cls, value: tuple[float, ...] | None) -> tuple[float, ...] | None:
        if value is not None and not all(math.isfinite(component) for component in value):
            raise ValueError("spatial outcome samples must contain finite vectors")
        if (
            value is not None
            and len(value) == 3
            and any(abs(component) > MAX_ABSOLUTE_POSITION_M for component in value)
        ):
            raise ValueError("spatial outcome positions exceed the local metric bound")
        if value is not None and len(value) == 4:
            magnitude = math.sqrt(sum(component * component for component in value))
            if not math.isclose(magnitude, 1.0, abs_tol=1e-3):
                raise ValueError("spatial outcome orientations must be normalized")
        return value


class SpatialOutcomeTrajectory(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_id: uuid.UUID
    samples: list[SpatialOutcomeSample] = Field(min_length=2, max_length=240)

    @model_validator(mode="after")
    def _strictly_increasing_offsets(self) -> SpatialOutcomeTrajectory:
        offsets = [sample.offset_seconds for sample in self.samples]
        if any(right <= left for left, right in zip(offsets, offsets[1:], strict=False)):
            raise ValueError("spatial outcome sample offsets must be strictly increasing")
        return self


class SpatialOutcomeNodeTrajectory(BaseModel):
    model_config = ConfigDict(extra="forbid")

    node_path: tuple[str, ...] = Field(min_length=1, max_length=32)
    samples: list[SpatialOutcomeSample] = Field(min_length=2, max_length=240)

    @field_validator("node_path", mode="before")
    @classmethod
    def _valid_node_path(cls, value: object) -> object:
        if (
            not isinstance(value, (list, tuple))
            or not value
            or any(
                not isinstance(segment, str)
                or not 1 <= len(segment) <= 128
                or segment in {".", ".."}
                or "/" in segment
                for segment in value
            )
        ):
            raise ValueError("spatial outcome visual node paths are invalid")
        return value

    @model_validator(mode="after")
    def _complete_pose_samples(self) -> SpatialOutcomeNodeTrajectory:
        if any(sample.orientation_quaternion_xyzw is None for sample in self.samples):
            raise ValueError("articulated visual nodes require complete poses")
        _strictly_increasing(self.samples)
        return self


class SpatialOutcomeArticulation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_id: uuid.UUID
    nodes: list[SpatialOutcomeNodeTrajectory] = Field(min_length=1, max_length=MAX_VISUAL_NODES)

    @model_validator(mode="after")
    def _unique_nodes(self) -> SpatialOutcomeArticulation:
        paths = [node.node_path for node in self.nodes]
        if len(paths) != len(set(paths)):
            raise ValueError("spatial outcome articulations cannot repeat visual nodes")
        return self


class SpatialSensorViewSample(BaseModel):
    model_config = ConfigDict(extra="forbid")

    offset_seconds: float = Field(ge=0, le=3600)
    position_m: tuple[float, float, float]
    orientation_quaternion_xyzw: tuple[float, float, float, float]
    horizontal_field_of_view_degrees: float = Field(gt=0, lt=180)
    vertical_field_of_view_degrees: float = Field(gt=0, lt=180)
    range_m: float = Field(gt=0, le=1_000_000)

    @field_validator(
        "offset_seconds",
        "horizontal_field_of_view_degrees",
        "vertical_field_of_view_degrees",
        "range_m",
    )
    @classmethod
    def _finite_scalar(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("sensor-view values must be finite")
        return value

    @field_validator("position_m", "orientation_quaternion_xyzw")
    @classmethod
    def _valid_pose(cls, value: tuple[float, ...]) -> tuple[float, ...]:
        return _bounded_vector(value, label="sensor view")


class SpatialSensorView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observer_entity_id: uuid.UUID
    local_forward_xyz: tuple[float, float, float]
    samples: list[SpatialSensorViewSample] = Field(min_length=2, max_length=240)

    @field_validator("local_forward_xyz")
    @classmethod
    def _normalized_forward(cls, value: tuple[float, ...]) -> tuple[float, ...]:
        _bounded_vector(value, label="sensor view")
        if not math.isclose(
            math.sqrt(sum(component * component for component in value)), 1.0, abs_tol=1e-3
        ):
            raise ValueError("sensor-view local forward must be normalized")
        return value

    @model_validator(mode="after")
    def _strictly_increasing_offsets(self) -> SpatialSensorView:
        _strictly_increasing(self.samples)
        return self


class SpatialContactEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    offset_seconds: float = Field(ge=0, le=3600)
    entity_ids: tuple[uuid.UUID, uuid.UUID]
    position_m: tuple[float, float, float]
    normal_xyz: tuple[float, float, float] | None = None
    impulse_newton_seconds: float | None = Field(default=None, ge=0, le=1_000_000_000)
    kind: Literal["contact", "collision", "grasp", "proximity"] = "contact"

    @field_validator("offset_seconds", "impulse_newton_seconds")
    @classmethod
    def _finite_scalar(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("contact-event values must be finite")
        return value

    @field_validator("position_m")
    @classmethod
    def _valid_position(cls, value: tuple[float, ...]) -> tuple[float, ...]:
        return _bounded_vector(value, label="contact event")

    @field_validator("normal_xyz")
    @classmethod
    def _valid_normal(cls, value: tuple[float, ...] | None) -> tuple[float, ...] | None:
        if value is None:
            return None
        _bounded_vector(value, label="contact event")
        if not math.isclose(
            math.sqrt(sum(component * component for component in value)), 1.0, abs_tol=1e-3
        ):
            raise ValueError("contact-event normals must be normalized")
        return value

    @model_validator(mode="after")
    def _distinct_entities(self) -> SpatialContactEvent:
        if self.entity_ids[0] == self.entity_ids[1]:
            raise ValueError("contact events require two distinct entities")
        return self


class SpatialOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_: Literal["lodge.spatial-outcome.v1", "lodge.spatial-outcome.v2"] = Field(alias="schema")
    frame_entity_id: uuid.UUID
    duration_seconds: Annotated[float, Field(gt=0, le=3600)]
    trajectories: list[SpatialOutcomeTrajectory] = Field(min_length=1, max_length=16)
    articulations: list[SpatialOutcomeArticulation] = Field(default_factory=list, max_length=16)
    sensor_views: list[SpatialSensorView] = Field(default_factory=list, max_length=MAX_SENSOR_VIEWS)
    contacts: list[SpatialContactEvent] = Field(default_factory=list, max_length=MAX_CONTACT_EVENTS)

    @field_validator("duration_seconds")
    @classmethod
    def _finite_duration(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("spatial outcome duration must be finite")
        return value

    @model_validator(mode="after")
    def _bounded_trajectories(self) -> SpatialOutcome:
        entity_ids = [trajectory.entity_id for trajectory in self.trajectories]
        if len(entity_ids) != len(set(entity_ids)):
            raise ValueError("spatial outcomes cannot repeat trajectory entities")
        if any(trajectory.samples[0].offset_seconds != 0 for trajectory in self.trajectories):
            raise ValueError("spatial outcome trajectories must start at zero")
        if any(
            not math.isclose(
                trajectory.samples[-1].offset_seconds,
                self.duration_seconds,
                abs_tol=1e-6,
            )
            for trajectory in self.trajectories
        ):
            raise ValueError("spatial outcome trajectories must span the declared duration")
        if self.schema_ == SPATIAL_OUTCOME_SCHEMA and (
            self.articulations or self.sensor_views or self.contacts
        ):
            raise ValueError("spatial outcome v1 cannot contain visual-state extensions")
        articulation_ids = [articulation.entity_id for articulation in self.articulations]
        if len(articulation_ids) != len(set(articulation_ids)):
            raise ValueError("spatial outcomes cannot repeat articulated entities")
        if any(
            not _series_spans(node.samples, self.duration_seconds)
            for articulation in self.articulations
            for node in articulation.nodes
        ):
            raise ValueError("articulated visual-node trajectories must span the duration")
        observer_ids = [view.observer_entity_id for view in self.sensor_views]
        if len(observer_ids) != len(set(observer_ids)):
            raise ValueError("spatial outcomes cannot repeat sensor views")
        if any(
            not _series_spans(view.samples, self.duration_seconds) for view in self.sensor_views
        ):
            raise ValueError("sensor-view trajectories must span the duration")
        if any(contact.offset_seconds > self.duration_seconds for contact in self.contacts):
            raise ValueError("contact events cannot exceed the outcome duration")
        return self


def validated_spatial_outcome(
    result: dict[str, Any],
    *,
    allowed_entity_ids: set[uuid.UUID],
    root_frame_entity_id: uuid.UUID,
    allowed_visual_node_paths: dict[uuid.UUID, set[tuple[str, ...]]] | None = None,
) -> dict[str, Any] | None:
    """Return one normalized alternate future, or reject an ungoverned claim."""

    raw = result.get("spatial_outcome")
    if raw is None:
        return None
    try:
        outcome = SpatialOutcome.model_validate(raw)
    except ValueError as exc:
        raise OperationValidationError("external task returned an invalid spatial outcome") from exc
    if outcome.frame_entity_id != root_frame_entity_id:
        raise OperationValidationError(
            "external task spatial outcome used a frame outside the task"
        )
    entity_ids = {trajectory.entity_id for trajectory in outcome.trajectories}
    entity_ids.update(articulation.entity_id for articulation in outcome.articulations)
    entity_ids.update(view.observer_entity_id for view in outcome.sensor_views)
    entity_ids.update(entity_id for contact in outcome.contacts for entity_id in contact.entity_ids)
    if not entity_ids <= allowed_entity_ids:
        raise OperationValidationError(
            "external task spatial outcome used an entity outside the task"
        )
    if outcome.articulations:
        allowed_paths = allowed_visual_node_paths or {}
        for articulation in outcome.articulations:
            declared = allowed_paths.get(articulation.entity_id, set())
            requested = {node.node_path for node in articulation.nodes}
            if not requested <= declared:
                raise OperationValidationError(
                    "external task spatial outcome used an undeclared geometry node"
                )
    return outcome.model_dump(mode="json", by_alias=True)


def _strictly_increasing(samples: list[Any]) -> None:
    offsets = [sample.offset_seconds for sample in samples]
    if any(right <= left for left, right in zip(offsets, offsets[1:], strict=False)):
        raise ValueError("spatial outcome sample offsets must be strictly increasing")


def _series_spans(samples: list[Any], duration_seconds: float) -> bool:
    return samples[0].offset_seconds == 0 and math.isclose(
        samples[-1].offset_seconds, duration_seconds, abs_tol=1e-6
    )


def _bounded_vector(value: tuple[float, ...], *, label: str) -> tuple[float, ...]:
    if not all(math.isfinite(component) for component in value):
        raise ValueError(f"{label} contains a non-finite vector")
    if len(value) == 3 and any(abs(component) > MAX_ABSOLUTE_POSITION_M for component in value):
        raise ValueError(f"{label} exceeds the local metric bound")
    if len(value) == 4:
        magnitude = math.sqrt(sum(component * component for component in value))
        if not math.isclose(magnitude, 1.0, abs_tol=1e-3):
            raise ValueError(f"{label} orientation must be normalized")
    return value


__all__ = [
    "SPATIAL_OUTCOME_SCHEMA",
    "SPATIAL_VISUAL_OUTCOME_SCHEMA",
    "SpatialOutcome",
    "SpatialOutcomeArticulation",
    "SpatialOutcomeNodeTrajectory",
    "SpatialOutcomeSample",
    "SpatialOutcomeTrajectory",
    "SpatialContactEvent",
    "SpatialSensorView",
    "SpatialSensorViewSample",
    "spatial_outcome_result",
    "validated_spatial_outcome",
]
