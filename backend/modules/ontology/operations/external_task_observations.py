"""Validate and address external-task spatial observations."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from backend.models.base import utcnow
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_protocol import (
    ExternalTaskCoverageObservation,
    ExternalTaskResolvedObservation,
    ExternalTaskStatus,
)
from backend.modules.ontology.spatial.coverage_evidence import SpatialCoverageInput
from backend.modules.ontology.spatial.observation_evidence import (
    SpatialEvidenceInput,
    SpatialIdentityCandidate,
)
from backend.modules.ontology.spatial.placements import SpatialObservation


def _source_locator(
    status: ExternalTaskStatus,
    *,
    effect_index: int,
    observer_entity_id: uuid.UUID | None,
    kind: str = "external_task_observation",
) -> dict[str, str | int]:
    return {
        "kind": kind,
        "operation_run_id": status.task_id,
        "effect_index": effect_index,
        **(
            {"observer_entity_id": str(observer_entity_id)}
            if observer_entity_id is not None
            else {}
        ),
    }


def external_task_observation_rows(
    status: ExternalTaskStatus,
    *,
    allowed_entities: set[uuid.UUID],
    allowed_frames: set[uuid.UUID],
    operation_created_at: datetime,
) -> tuple[
    list[SpatialEvidenceInput],
    list[SpatialObservation],
    list[SpatialCoverageInput],
]:
    first_index = status.cursor - len(status.observations)
    if first_index < 0:
        raise OperationValidationError("external task observation cursor precedes its batch")
    created_at = operation_created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    earliest = created_at - timedelta(minutes=5)
    latest = utcnow() + timedelta(minutes=5)
    for observation in status.observations:
        if observation.frame_entity_id not in allowed_frames:
            raise OperationValidationError("external task endpoint used a frame outside the task")
        if (
            observation.observer_entity_id is not None
            and observation.observer_entity_id not in allowed_entities
        ):
            raise OperationValidationError(
                "external task endpoint used an observer outside the task"
            )
        if not earliest <= observation.observed_at <= latest:
            raise OperationValidationError(
                "external task endpoint observation timestamp is outside the task"
            )
        if isinstance(observation, ExternalTaskCoverageObservation):
            continue
        observed_entity_ids = (
            {observation.entity_id}
            if isinstance(observation, ExternalTaskResolvedObservation)
            else {candidate.entity_id for candidate in observation.identity_candidates}
        )
        if not observed_entity_ids <= allowed_entities:
            raise OperationValidationError(
                "external task endpoint observed an entity outside the task"
            )
    evidence: list[SpatialEvidenceInput] = []
    resolved: list[SpatialObservation] = []
    coverage: list[SpatialCoverageInput] = []
    for index, row in enumerate(status.observations):
        effect_index = first_index + index
        if isinstance(row, ExternalTaskCoverageObservation):
            coverage.append(
                SpatialCoverageInput(
                    source_claim_key=f"effect:{effect_index}",
                    frame_entity_id=row.frame_entity_id,
                    observer_entity_id=row.observer_entity_id,
                    origin_m=row.origin_m,
                    endpoint_m=row.endpoint_m,
                    terminal_kind=row.terminal_kind,
                    observed_at=row.observed_at,
                    confidence=row.confidence,
                    source_locator=_source_locator(
                        status,
                        effect_index=effect_index,
                        observer_entity_id=row.observer_entity_id,
                        kind="external_task_coverage",
                    ),
                )
            )
            continue
        locator = _source_locator(
            status,
            effect_index=effect_index,
            observer_entity_id=row.observer_entity_id,
        )
        if isinstance(row, ExternalTaskResolvedObservation):
            resolved_entity_id = row.entity_id
            detection_id = None
            identity_candidates: tuple[SpatialIdentityCandidate, ...] = ()
        else:
            resolved_entity_id = None
            detection_id = row.detection_id
            identity_candidates = tuple(
                SpatialIdentityCandidate(
                    entity_id=candidate.entity_id,
                    likelihood=candidate.likelihood,
                )
                for candidate in row.identity_candidates
            )
        evidence.append(
            SpatialEvidenceInput(
                source_claim_key=f"effect:{effect_index}",
                frame_entity_id=row.frame_entity_id,
                observer_entity_id=row.observer_entity_id,
                resolved_entity_id=resolved_entity_id,
                detection_id=detection_id,
                identity_candidates=identity_candidates,
                position_m=row.position_m,
                orientation_quaternion_xyzw=row.orientation_quaternion_xyzw,
                observed_at=row.observed_at,
                confidence=row.confidence,
                source_locator=locator,
            )
        )
        if isinstance(row, ExternalTaskResolvedObservation):
            resolved.append(
                SpatialObservation(
                    entity_id=row.entity_id,
                    frame_entity_id=row.frame_entity_id,
                    x_m=row.position_m[0],
                    y_m=row.position_m[1],
                    z_m=row.position_m[2],
                    observed_at=row.observed_at,
                    confidence=row.confidence,
                    orientation_quaternion=row.orientation_quaternion_xyzw,
                    source_locator=locator,
                )
            )
    return evidence, resolved, coverage


__all__ = ["external_task_observation_rows"]
