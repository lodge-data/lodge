"""Governed selection of an evidence-backed spatial pose candidate."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session

from backend.core.ontology.branch_visibility import is_main_owned, is_owned_by
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.site_models import (
    SiteModelVersion,
    SpatialFrameTransform,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.resource_task import (
    single_driver_role,
    validate_driver_roles,
)
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_MANUAL_ASSERTED,
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.spatial.merged_identities import spatial_identity_fold
from backend.modules.ontology.spatial.placements import set_frame_transform
from backend.modules.ontology.spatial.snapshot_integrity import verify_spatial_world_snapshot
from backend.modules.ontology.spatial.snapshots import capture_spatial_world_snapshot

DRIVER = "spatial_candidate_selection"
DEFAULT_PARAMETER = "candidate_transform_id"
CONSTRAINT_STATUSES = frozenset({"satisfied", "violated", "unevaluated"})


def validate_spatial_candidate_selection_config(config: dict[str, Any]) -> None:
    try:
        uuid.UUID(str(config.get("site_model_id")))
    except (TypeError, ValueError) as exc:
        raise OperationValidationError(f"{DRIVER} requires a valid site_model_id") from exc
    validate_driver_roles(config, driver=DRIVER, config_keys=("subject_role",))
    parameter = config.get("candidate_transform_id_parameter", DEFAULT_PARAMETER)
    if not isinstance(parameter, str) or not parameter.strip():
        raise OperationValidationError(
            f"{DRIVER} candidate_transform_id_parameter must be non-empty"
        )
    statuses = config.get("allowed_constraint_statuses", ["satisfied"])
    if not isinstance(statuses, list) or not statuses:
        raise OperationValidationError(f"{DRIVER} allowed_constraint_statuses must be a list")
    if any(not isinstance(status, str) for status in statuses):
        raise OperationValidationError(f"{DRIVER} allowed_constraint_statuses must contain strings")
    if len(statuses) != len(set(statuses)):
        raise OperationValidationError(
            f"{DRIVER} allowed_constraint_statuses must not contain duplicates"
        )
    invalid = sorted(set(statuses) - CONSTRAINT_STATUSES)
    if invalid:
        raise OperationValidationError(f"{DRIVER} has unsupported constraint statuses: {invalid}")


def execute_spatial_candidate_selection(
    session: Session,
    *,
    run: OntologyOperationRun,
    roles: dict[str, tuple[Entity, ...]],
    config: dict[str, Any],
) -> dict[str, Any]:
    validate_spatial_candidate_selection_config(config)
    subject = single_driver_role(
        roles,
        config,
        driver=DRIVER,
        config_key="subject_role",
    )
    model = _model(session, run=run, config=config)
    parameter = str(config.get("candidate_transform_id_parameter", DEFAULT_PARAMETER))
    try:
        candidate_id = uuid.UUID(str((run.parameters or {}).get(parameter)))
    except (TypeError, ValueError) as exc:
        raise OperationValidationError(f"{DRIVER} requires parameter {parameter!r}") from exc

    input_snapshot = capture_spatial_world_snapshot(
        session,
        model=model,
        captured_by=run.executed_by,
        source_operation_run_id=run.id,
        label=f"Candidate selection input for operation {run.id}",
    )
    if not verify_spatial_world_snapshot(input_snapshot):
        raise OperationValidationError("candidate selection input snapshot failed verification")
    frame = _snapshot_frame(input_snapshot.snapshot, subject.id)
    evidence = (frame.get("belief") or {}).get("evidence") or []
    selected_audit = next(
        (row for row in evidence if row.get("transform_id") == str(candidate_id)),
        None,
    )
    if selected_audit is None or selected_audit.get("constraint_status") not in CONSTRAINT_STATUSES:
        raise OperationValidationError("candidate transform has no frozen physical audit")
    if not isinstance(selected_audit.get("constraints"), list):
        raise OperationValidationError("candidate transform has malformed physical audit")
    allowed_statuses = list(config.get("allowed_constraint_statuses", ["satisfied"]))
    if selected_audit["constraint_status"] not in allowed_statuses:
        raise OperationValidationError(
            "candidate constraint status is not allowed by operation policy"
        )
    candidate = session.get(SpatialFrameTransform, candidate_id)
    if candidate is None:
        raise OperationValidationError("candidate transform is outside operation scope")
    # The snapshot presents claims stored under merged members on their
    # survivors, so the candidate's frames are compared as presented.
    identity_fold = spatial_identity_fold(
        session,
        project_id=run.project_id,
        entity_ids={
            model.facility_entity_id,
            candidate.child_entity_id,
            candidate.parent_entity_id,
        },
    )
    if (
        candidate.site_model_id != model.id
        or identity_fold.of(candidate.child_entity_id) != subject.id
        or candidate.project_id != run.project_id
        or candidate.tenant_id != run.tenant_id
        or candidate.project_branch_id != run.project_branch_id
        or candidate.observed_at is None
    ):
        raise OperationValidationError("candidate transform is outside operation scope")
    parent = session.get(Entity, identity_fold.of(candidate.parent_entity_id))
    if parent is None or parent.project_id != run.project_id or parent.tenant_id != run.tenant_id:
        raise OperationValidationError("candidate parent frame is outside operation scope")
    inherited_root = (
        not is_main_owned(run)
        and is_main_owned(parent)
        and parent.id == identity_fold.of(model.facility_entity_id)
    )
    if not is_owned_by(parent, run.project_branch_id, session) and not inherited_root:
        raise OperationValidationError("candidate parent frame is outside operation scope")

    decision = {
        "schema": "lodge.spatial-candidate-decision.v1",
        "candidate_transform_id": str(candidate.id),
        "candidate_claim_fingerprint": candidate.claim_fingerprint,
        "candidate_constraint_status": selected_audit["constraint_status"],
        "candidate_constraints": selected_audit["constraints"],
        "allowed_constraint_statuses": allowed_statuses,
        "alternatives": evidence,
        "input_snapshot_id": str(input_snapshot.id),
        "input_snapshot_hash": input_snapshot.content_hash,
    }
    projection_run, envelope = start_projection_run(
        session,
        project_id=run.project_id,
        tenant_id=run.tenant_id,
        source_asset_kind=AssetKind.ONTOLOGY_OPERATION,
        source_asset_id=run.id,
        source_locator={
            "kind": "spatial_candidate_selection",
            "operation_run_id": str(run.id),
        },
        policy_id="lodge.spatial-candidate-decision.v1",
        trigger_kind="ontology_operation",
        projector_id=f"resource_task:{DRIVER}",
        write_scope=f"resource_task_spatial_selection:{run.id}",
        actor_id=run.executed_by,
        metadata=decision,
        confidence=candidate.confidence,
        review_status=REVIEW_STATUS_MANUAL_ASSERTED,
    )
    asserted = set_frame_transform(
        session,
        model=model,
        child=subject,
        parent=parent,
        position_m=(candidate.x_m, candidate.y_m, candidate.z_m),
        observed_at=datetime.now(timezone.utc),
        projection_envelope=envelope,
        orientation_quaternion=(candidate.qx, candidate.qy, candidate.qz, candidate.qw),
        uncertainty=candidate.uncertainty,
    )
    complete_projection_run(
        session,
        projection_run,
        metadata={**decision, "asserted_transform_id": str(asserted.id)},
    )
    output_snapshot = capture_spatial_world_snapshot(
        session,
        model=model,
        captured_by=run.executed_by,
        source_operation_run_id=run.id,
        label=f"Candidate selection result for operation {run.id}",
    )
    if not verify_spatial_world_snapshot(output_snapshot):
        raise OperationValidationError("candidate selection output snapshot failed verification")
    output_frame = _snapshot_frame(output_snapshot.snapshot, subject.id)
    if output_frame.get("transform_id") != str(asserted.id):
        raise OperationValidationError("candidate selection did not become the current belief")
    return {
        **decision,
        "projection_run_id": str(projection_run.id),
        "asserted_transform_id": str(asserted.id),
        "output_snapshot_id": str(output_snapshot.id),
        "output_snapshot_hash": output_snapshot.content_hash,
    }


def _model(
    session: Session, *, run: OntologyOperationRun, config: dict[str, Any]
) -> SiteModelVersion:
    model = session.get(SiteModelVersion, uuid.UUID(str(config["site_model_id"])))
    if (
        model is None
        or model.status != "ready"
        or model.project_id != run.project_id
        or model.tenant_id != run.tenant_id
        or model.project_branch_id != run.project_branch_id
    ):
        raise OperationValidationError("candidate selection site model is unavailable")
    return model


def _snapshot_frame(payload: dict[str, Any], entity_id: uuid.UUID) -> dict[str, Any]:
    row = next(
        (item for item in payload.get("entities", []) if item.get("id") == str(entity_id)),
        None,
    )
    frame = row.get("frame") if isinstance(row, dict) else None
    if not isinstance(frame, dict):
        raise OperationValidationError("candidate selection subject is not in the world snapshot")
    return frame


__all__ = [
    "execute_spatial_candidate_selection",
    "validate_spatial_candidate_selection_config",
]
