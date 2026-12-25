"""Scenario-only helpers for the real active-perception tasking gate."""

from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.resource_task import execute_resource_task
from integrations.isaac_sim.evaluator_world import SCHEMA as EVALUATOR_WORLD_SCHEMA

PHYSICAL_ITEM_POSITION_M = [0.48, 0.12, 0.0258]


def create_external_operation(
    session: Session,
    *,
    project: Project,
    actor_id: uuid.UUID,
    name: str,
    config: dict[str, Any],
) -> OntologyOperationTypeDefinition:
    return create_operation_type(
        session,
        project=project,
        name=name,
        display_name=name.replace("_", " ").title(),
        target_entity_type="mobile_robot",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="resource_task",
        adapter_config=config,
        actor_id=actor_id,
    )


def execute_external_operation(
    session: Session,
    *,
    operation: OntologyOperationTypeDefinition,
    target: Entity,
    actor_id: uuid.UUID,
) -> tuple[OntologyOperationRun, dict[str, Any], dict[str, Any]]:
    run = create_operation_run(
        session,
        operation_type=operation,
        target_entity=target,
        actor_id=actor_id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execute_operation_run(
        session,
        run=run,
        actor_id=actor_id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    session.commit()
    queued = dict(run.result or {})
    execute_resource_task(session, run_id=run.id)
    session.commit()
    session.refresh(run)
    if run.status != "succeeded":
        raise AssertionError(run.error or f"external operation ended in {run.status}")
    result = run.result["resource_task"]["external_task"]
    return run, result, queued


def active_sensor(
    observer_index: int,
    item_id: uuid.UUID,
    *,
    interval: int,
    seed: int,
    noise_m: float,
) -> dict[str, Any]:
    primary = observer_index == 0
    return {
        "observer_role": "observers",
        "observer_index": observer_index,
        "local_forward": [0.0, 1.0, 0.0],
        "field_of_view_degrees": 30.0,
        "max_range_m": 2.0,
        "sample_interval_frames": interval,
        "confidence": 0.92 if primary else 0.87,
        "measurement_model": {
            "seed": seed,
            "dropout_probability": 0.0,
            "position_noise_max_m": noise_m,
        },
        "active_viewpoint": {
            "target_entity_ids": [str(item_id)],
            "candidate_count": 8,
            "standoff_m": 0.75 if primary else 0.55,
            "height_offset_m": 0.15 if primary else 0.3,
            "clearance_m": 0.05,
            "motion_frames": 30,
        },
    }


def evaluator_world(directory: Path, item_id: uuid.UUID) -> tuple[Path, str]:
    payload = {
        "entities": [
            {
                "entity_id": str(item_id),
                "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                "position_m": PHYSICAL_ITEM_POSITION_M,
            }
        ],
        "identity_assumption": "externally_resolvable",
        "schema": EVALUATOR_WORLD_SCHEMA,
        "world_id": "two-stage-replanning-test",
    }
    content = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    path = directory / "evaluator-world.json"
    path.write_bytes(content)
    return path, hashlib.sha256(content).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()
