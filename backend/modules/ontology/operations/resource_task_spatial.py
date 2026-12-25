"""Deterministic spatial simulation driver for ontology resource tasks."""

from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta
from typing import Any, cast

from sqlmodel import Session

from backend.core.ontology.branch_visibility import is_owned_by
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.site_models import SiteModelVersion
from backend.modules.assets import AssetKind
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.progress import record_operation_progress
from backend.modules.ontology.operations.resource_task import (
    single_driver_role,
    validate_driver_roles,
)
from backend.modules.ontology.projection.contract import (
    ProjectionEnvelope,
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.spatial.frame_graph import SpatialPose
from backend.modules.ontology.spatial.placements import set_frame_transform
from backend.modules.ontology.spatial.snapshot_integrity import (
    verify_spatial_world_snapshot,
)
from backend.modules.ontology.spatial.snapshots import capture_spatial_world_snapshot

DEFAULT_DURATION_SECONDS = 30
DEFAULT_SAMPLES_PER_LEG = 8
DEFAULT_CARRY_HEIGHT_M = 0.3


class SpatialSimulationCancelled(Exception):
    """The worker observed a cooperative cancellation request."""


def validate_spatial_simulation_config(config: dict[str, Any]) -> None:
    try:
        uuid.UUID(str(config.get("site_model_id")))
    except (TypeError, ValueError) as exc:
        raise OperationValidationError("spatial_simulation requires a valid site_model_id") from exc
    validate_driver_roles(
        config,
        driver="spatial_simulation",
        config_keys=("resource_role", "item_role", "destination_role"),
    )
    duration = config.get("duration_seconds", DEFAULT_DURATION_SECONDS)
    samples = config.get("samples_per_leg", DEFAULT_SAMPLES_PER_LEG)
    if not isinstance(duration, (int, float)) or not 2 <= float(duration) <= 3600:
        raise OperationValidationError(
            "spatial_simulation duration_seconds must be between 2 and 3600"
        )
    if not isinstance(samples, int) or not 2 <= samples <= 120:
        raise OperationValidationError(
            "spatial_simulation samples_per_leg must be between 2 and 120"
        )
    _vector(config.get("delivery_offset_m", [0.0, -0.6, 0.45]))
    carry_height = config.get("carry_height_m", DEFAULT_CARRY_HEIGHT_M)
    if (
        not isinstance(carry_height, (int, float))
        or not math.isfinite(float(carry_height))
        or not 0 <= float(carry_height) <= 10
    ):
        raise OperationValidationError("spatial_simulation carry_height_m must be between 0 and 10")


def execute_spatial_simulation(
    session: Session,
    *,
    run: OntologyOperationRun,
    roles: dict[str, tuple[Entity, ...]],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Write a two-leg pickup/delivery path into the existing frame graph.

    This is intentionally kinematic: it validates entity roles and frame scope,
    then writes deterministic transforms. It does not claim collision or dynamics
    fidelity; a physics engine can provide the same transform contract later.
    """

    validate_spatial_simulation_config(config)
    resource = single_driver_role(
        roles, config, driver="spatial_simulation", config_key="resource_role"
    )
    item = single_driver_role(roles, config, driver="spatial_simulation", config_key="item_role")
    destination = single_driver_role(
        roles, config, driver="spatial_simulation", config_key="destination_role"
    )
    if len({resource.id, item.id, destination.id}) != 3:
        raise OperationValidationError(
            "spatial_simulation resource, item, and destination roles must be distinct"
        )
    model = session.get(SiteModelVersion, uuid.UUID(str(config["site_model_id"])))
    if (
        model is None
        or model.status != "ready"
        or model.project_id != run.project_id
        or model.tenant_id != run.tenant_id
        or model.project_branch_id != run.project_branch_id
    ):
        raise OperationValidationError("spatial simulation site model is unavailable")
    root = session.get(Entity, model.facility_entity_id)
    if (
        root is None
        or root.project_id != run.project_id
        or root.tenant_id != run.tenant_id
        or not is_owned_by(root, run.project_branch_id, session)
    ):
        raise OperationValidationError("spatial simulation root frame is unavailable")
    snapshot = capture_spatial_world_snapshot(
        session,
        model=model,
        captured_by=run.executed_by,
        source_operation_run_id=run.id,
        label=f"Input for operation {run.id}",
    )
    if not verify_spatial_world_snapshot(snapshot):
        raise OperationValidationError("spatial simulation input snapshot failed verification")

    end_at = utcnow()
    duration = float(config.get("duration_seconds", DEFAULT_DURATION_SECONDS))
    start_at = end_at - timedelta(seconds=duration)
    resource_start = _snapshot_pose(snapshot.snapshot, resource)
    item_start = _snapshot_pose(snapshot.snapshot, item)
    destination_pose = _snapshot_pose(snapshot.snapshot, destination)

    delivery_offset = _vector(config.get("delivery_offset_m", [0.0, -0.6, 0.45]))
    carry_height = float(config.get("carry_height_m", DEFAULT_CARRY_HEIGHT_M))
    delivery_position = (
        destination_pose.position[0] + delivery_offset[0],
        destination_pose.position[1] + delivery_offset[1],
        destination_pose.position[2] + delivery_offset[2],
    )
    pickup_resource_position = (
        item_start.position[0],
        item_start.position[1],
        item_start.position[2] - carry_height,
    )
    delivery_resource_position = (
        delivery_position[0],
        delivery_position[1],
        delivery_position[2] - carry_height,
    )
    samples = int(config.get("samples_per_leg", DEFAULT_SAMPLES_PER_LEG))
    projection_run, envelope = start_projection_run(
        session,
        project_id=run.project_id,
        tenant_id=run.tenant_id,
        source_asset_kind=AssetKind.ONTOLOGY_OPERATION,
        source_asset_id=run.id,
        source_locator={
            "kind": "ontology_operation",
            "operation_run_id": str(run.id),
        },
        trigger_kind="ontology_operation",
        projector_id="resource_task:spatial_simulation",
        write_scope=f"resource_task_spatial:{run.id}",
        actor_id=run.executed_by,
        metadata={
            "simulation_kind": "kinematic",
            "site_model_id": str(model.id),
            "world_snapshot_id": str(snapshot.id),
            "world_snapshot_hash": snapshot.content_hash,
        },
    )
    written = 0
    pickup_at = start_at + timedelta(seconds=duration / 2)
    try:
        written += _write_leg(
            session,
            model=model,
            root=root,
            entity=resource,
            start=resource_start,
            end=SpatialPose(pickup_resource_position, item_start.quaternion),
            start_at=start_at,
            end_at=pickup_at,
            samples=samples,
            envelope=envelope,
        )
        set_frame_transform(
            session,
            model=model,
            child=item,
            parent=resource,
            position_m=(0.0, 0.0, carry_height),
            observed_at=pickup_at,
            projection_envelope=envelope,
        )
        written += 1
        _progress(session, run, "pickup", f"Picked up {item.canonical_name}")
        _require_not_cancelled(session, run)
        written += _write_leg(
            session,
            model=model,
            root=root,
            entity=resource,
            start=SpatialPose(pickup_resource_position, item_start.quaternion),
            end=SpatialPose(delivery_resource_position, destination_pose.quaternion),
            start_at=pickup_at,
            end_at=end_at,
            samples=samples,
            envelope=envelope,
            include_start=False,
        )
        set_frame_transform(
            session,
            model=model,
            child=item,
            parent=root,
            position_m=delivery_position,
            observed_at=end_at,
            projection_envelope=envelope,
            orientation_quaternion=destination_pose.quaternion,
        )
        written += 1
        _progress(session, run, "delivery", f"Delivered {item.canonical_name}")
        complete_projection_run(
            session,
            projection_run,
            metadata={"transform_count": written},
        )
    except SpatialSimulationCancelled as exc:
        complete_projection_run(
            session,
            projection_run,
            status="blocked",
            failure_summary=str(exc),
        )
        raise
    except Exception as exc:
        complete_projection_run(
            session,
            projection_run,
            status="failed",
            failure_summary=str(exc),
        )
        raise
    return {
        "simulation_kind": "kinematic",
        "projection_run_id": str(projection_run.id),
        "world_snapshot_id": str(snapshot.id),
        "world_snapshot_hash": snapshot.content_hash,
        "site_model_id": str(model.id),
        "resource_entity_id": str(resource.id),
        "item_entity_id": str(item.id),
        "destination_entity_id": str(destination.id),
        "started_at": start_at.isoformat(),
        "pickup_at": pickup_at.isoformat(),
        "completed_at": end_at.isoformat(),
        "transform_count": written,
        "waypoints_m": [
            list(resource_start.position),
            list(pickup_resource_position),
            list(delivery_resource_position),
        ],
        "delivered_item_position_m": list(delivery_position),
    }


def _snapshot_pose(payload: dict[str, Any], entity: Entity) -> SpatialPose:
    row = next(
        (
            candidate
            for candidate in payload.get("entities", [])
            if candidate.get("id") == str(entity.id)
        ),
        None,
    )
    frame = row.get("frame") if isinstance(row, dict) else None
    position = frame.get("position_m") if isinstance(frame, dict) else None
    quaternion = frame.get("orientation_quaternion") if isinstance(frame, dict) else None
    if (
        not isinstance(position, list)
        or len(position) != 3
        or not isinstance(quaternion, list)
        or len(quaternion) != 4
    ):
        raise OperationValidationError(
            f"spatial_simulation role entity {entity.canonical_name!r} is not placed"
        )
    try:
        pose = SpatialPose(
            cast(tuple[float, float, float], tuple(float(value) for value in position)),
            cast(
                tuple[float, float, float, float],
                tuple(float(value) for value in quaternion),
            ),
        )
    except (TypeError, ValueError) as exc:
        raise OperationValidationError(
            f"spatial_simulation role entity {entity.canonical_name!r} has an invalid pose"
        ) from exc
    if not all(math.isfinite(value) for value in (*pose.position, *pose.quaternion)):
        raise OperationValidationError(
            f"spatial_simulation role entity {entity.canonical_name!r} has a non-finite pose"
        )
    return pose


def _write_leg(
    session: Session,
    *,
    model: SiteModelVersion,
    root: Entity,
    entity: Entity,
    start: SpatialPose,
    end: SpatialPose,
    start_at: datetime,
    end_at: datetime,
    samples: int,
    envelope: ProjectionEnvelope,
    include_start: bool = True,
) -> int:
    first_index = 0 if include_start else 1
    for index in range(first_index, samples):
        fraction = index / (samples - 1)
        position = (
            start.position[0] + (end.position[0] - start.position[0]) * fraction,
            start.position[1] + (end.position[1] - start.position[1]) * fraction,
            start.position[2] + (end.position[2] - start.position[2]) * fraction,
        )
        observed_at = start_at + (end_at - start_at) * fraction
        set_frame_transform(
            session,
            model=model,
            child=entity,
            parent=root,
            position_m=position,
            observed_at=observed_at,
            projection_envelope=envelope,
        )
    return samples - first_index


def _vector(value: object) -> tuple[float, float, float]:
    if not isinstance(value, list) or len(value) != 3:
        raise OperationValidationError("delivery_offset_m must contain three numbers")
    try:
        vector = tuple(float(component) for component in value)
    except (TypeError, ValueError) as exc:
        raise OperationValidationError("delivery_offset_m must contain three numbers") from exc
    if not all(math.isfinite(component) for component in vector):
        raise OperationValidationError("delivery_offset_m must contain finite numbers")
    return (vector[0], vector[1], vector[2])


def _require_not_cancelled(session: Session, run: OntologyOperationRun) -> None:
    session.refresh(run)
    if run.cancel_requested_at is not None:
        raise SpatialSimulationCancelled("Task cancelled during spatial simulation")


def _progress(session: Session, run: OntologyOperationRun, stage: str, detail: str) -> None:
    record_operation_progress(
        session,
        run=run,
        operation_kind="ontology_resource_task",
        stage=stage,
        detail=detail,
    )
    session.flush()


__all__ = [
    "SpatialSimulationCancelled",
    "execute_spatial_simulation",
    "validate_spatial_simulation_config",
]
