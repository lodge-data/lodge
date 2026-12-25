"""Resolve the verified ontology world used by an external task."""

from __future__ import annotations

import math
import re
import uuid
from typing import Any

from sqlmodel import Session

from backend.core.ontology.branch_visibility import is_owned_by
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.site_models import SiteModelVersion, SpatialWorldSnapshot
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.spatial.snapshot_integrity import verify_spatial_world_snapshot
from backend.modules.ontology.spatial.snapshots import capture_spatial_world_snapshot

_PARAMETER_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")


def parse_world_snapshot_parameter(config: dict[str, Any]) -> str | None:
    value = config.get("world_snapshot_parameter")
    if value is None:
        return None
    if not isinstance(value, str) or not _PARAMETER_NAME.fullmatch(value):
        raise OperationValidationError(
            "external_task world_snapshot_parameter must be a valid parameter name"
        )
    return value


def resolve_external_task_context(
    session: Session,
    *,
    run: OntologyOperationRun,
    entities: tuple[Entity, ...],
    config: dict[str, Any],
) -> tuple[
    SiteModelVersion,
    Entity,
    SpatialWorldSnapshot,
    dict[uuid.UUID, dict[str, Any]],
]:
    model = session.get(SiteModelVersion, uuid.UUID(str(config["site_model_id"])))
    if (
        model is None
        or model.status != "ready"
        or model.project_id != run.project_id
        or model.tenant_id != run.tenant_id
        or model.project_branch_id != run.project_branch_id
    ):
        raise OperationValidationError("external task site model is unavailable")
    root = session.get(Entity, model.facility_entity_id)
    if (
        root is None
        or root.project_id != run.project_id
        or root.tenant_id != run.tenant_id
        or not is_owned_by(root, run.project_branch_id, session)
    ):
        raise OperationValidationError("external task root frame is unavailable")
    snapshot = _resolve_world_snapshot(session, run=run, model=model, config=config)
    bindings = {entity.id: _snapshot_binding(snapshot.snapshot, entity) for entity in entities}
    return model, root, snapshot, bindings


def _resolve_world_snapshot(
    session: Session,
    *,
    run: OntologyOperationRun,
    model: SiteModelVersion,
    config: dict[str, Any],
) -> SpatialWorldSnapshot:
    parameter = parse_world_snapshot_parameter(config)
    raw_snapshot_id = (run.parameters or {}).get(parameter) if parameter else None
    if raw_snapshot_id is None:
        snapshot = capture_spatial_world_snapshot(
            session,
            model=model,
            captured_by=run.executed_by,
            source_operation_run_id=run.id,
            label=f"external task input for operation {run.id}",
        )
    else:
        try:
            snapshot_id = uuid.UUID(str(raw_snapshot_id))
        except (TypeError, ValueError) as exc:
            raise OperationValidationError(
                f"external task parameter {parameter!r} must identify a world snapshot"
            ) from exc
        pinned_snapshot = session.get(SpatialWorldSnapshot, snapshot_id)
        if (
            pinned_snapshot is None
            or pinned_snapshot.site_model_id != model.id
            or pinned_snapshot.project_id != run.project_id
            or pinned_snapshot.tenant_id != run.tenant_id
            or pinned_snapshot.project_branch_id != run.project_branch_id
        ):
            raise OperationValidationError("external task world snapshot is unavailable")
        snapshot = pinned_snapshot
    if not verify_spatial_world_snapshot(snapshot):
        raise OperationValidationError("external task input snapshot failed verification")
    return snapshot


def _snapshot_binding(payload: dict[str, Any], entity: Entity) -> dict[str, Any]:
    row = next(
        (
            candidate
            for candidate in payload.get("entities", [])
            if candidate.get("id") == str(entity.id)
        ),
        None,
    )
    frame = row.get("frame") if isinstance(row, dict) else None
    geometry = row.get("geometry") if isinstance(row, dict) else None
    position = frame.get("position_m") if isinstance(frame, dict) else None
    orientation = frame.get("orientation_quaternion") if isinstance(frame, dict) else None
    if (
        not isinstance(position, list)
        or len(position) != 3
        or not isinstance(orientation, list)
        or len(orientation) != 4
    ):
        raise OperationValidationError(
            f"external_task role entity {entity.canonical_name!r} is not placed"
        )
    if not all(
        isinstance(value, (int, float)) and math.isfinite(float(value))
        for value in (*position, *orientation)
    ):
        raise OperationValidationError(
            f"external_task role entity {entity.canonical_name!r} has an invalid pose"
        )
    if not isinstance(geometry, dict):
        raise OperationValidationError(
            f"external_task role entity {entity.canonical_name!r} has no governed geometry"
        )
    return {
        "position_m": position,
        "orientation_quaternion": orientation,
        "geometry": geometry,
    }


__all__ = ["parse_world_snapshot_parameter", "resolve_external_task_context"]
