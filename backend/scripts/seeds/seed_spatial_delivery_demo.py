"""Seed an ontology-native, spatially simulated drink-delivery scenario."""

from __future__ import annotations

import argparse
import uuid

from sqlmodel import Session, col, select

import backend.modules.ontology  # noqa: F401
from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    STRATUM_WORLD,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.models.registry import register_models
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_types.crud import create_type_definition
from backend.modules.ontology.operations import create_operation_type, update_operation_type
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_MANUAL_ASSERTED,
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.relationship_types.crud import create_relationship_type
from backend.modules.ontology.spatial.placements import place_entity
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine
from backend.scripts.seeds.seed_spatial_room_demo import _model, _placed_entities, _room

ROBOT_NAME = "Apartment delivery rover"
DRINK_NAME = "Cold water bottle"
DESTINATION_NAME = "Living room sofa"
OPERATION_NAME = "deliver_assigned_drink"


def _ensure_entity_type(
    session: Session,
    project: Project,
    *,
    name: str,
    display_name: str,
    operational: bool = False,
) -> EntityTypeDefinition:
    existing = session.exec(
        select(EntityTypeDefinition)
        .where(EntityTypeDefinition.project_id == project.id)
        .where(EntityTypeDefinition.name == name)
        .where(col(EntityTypeDefinition.deprecated_at).is_(None))
    ).first()
    if existing is not None:
        return existing
    operational_config = (
        {
            "enabled": True,
            "initial_state": "available",
            "states": [
                {"name": "available", "display_name": "Available"},
                {"name": "delivering", "display_name": "Delivering"},
                {"name": "failed", "display_name": "Failed", "terminal": True},
                {"name": "cancelled", "display_name": "Cancelled", "terminal": True},
            ],
        }
        if operational
        else None
    )
    return create_type_definition(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=display_name,
        stratum=STRATUM_OPERATIONAL if operational else STRATUM_WORLD,
        operational_config=operational_config,
        created_by=project.owner_id,
    )


def _ensure_relationship_type(
    session: Session,
    project: Project,
    *,
    name: str,
    display_name: str,
    to_entity_type: str,
) -> RelationshipTypeDefinition:
    existing = session.exec(
        select(RelationshipTypeDefinition)
        .where(RelationshipTypeDefinition.project_id == project.id)
        .where(RelationshipTypeDefinition.name == name)
        .where(col(RelationshipTypeDefinition.deprecated_at).is_(None))
    ).first()
    if existing is not None:
        return existing
    return create_relationship_type(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=display_name,
        from_entity_type="mobile_robot",
        to_entity_type=to_entity_type,
        cardinality="many_to_one",
        created_by=project.owner_id,
    )


def _entity(session: Session, project: Project, name: str) -> Entity | None:
    return session.exec(
        select(Entity)
        .where(Entity.project_id == project.id)
        .where(Entity.canonical_name == name)
        .where(col(Entity.archived_at).is_(None))
    ).first()


def seed_delivery_scenario(session: Session, project: Project) -> dict[str, uuid.UUID]:
    room = _room(session, project)
    model = _model(session, project, room)
    if model.status != "ready":
        raise ValueError(model.error or f"model validation ended in {model.status}")
    _placed_entities(session, project, room, model)

    for name, display_name, operational in (
        ("room", "Room", False),
        ("furniture", "Furniture", False),
        ("drink", "Drink", False),
        ("mobile_robot", "Mobile robot", True),
    ):
        _ensure_entity_type(
            session,
            project,
            name=name,
            display_name=display_name,
            operational=operational,
        )
    _ensure_relationship_type(
        session,
        project,
        name="assigned_item",
        display_name="Assigned item",
        to_entity_type="drink",
    )
    _ensure_relationship_type(
        session,
        project,
        name="delivery_destination",
        display_name="Delivery destination",
        to_entity_type="furniture",
    )

    projection_run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=room.id,
        trigger_kind="spatial_delivery_demo",
        projector_id="spatial_delivery_demo",
        write_scope=f"spatial_delivery_demo:{model.id}",
        actor_id=project.owner_id,
        confidence=1.0,
        review_status=REVIEW_STATUS_MANUAL_ASSERTED,
        metadata={"site_model_id": str(model.id)},
    )
    robot = _entity(session, project, ROBOT_NAME) or create_entity(
        session,
        project.id,
        "mobile_robot",
        ROBOT_NAME,
        properties={
            "availability": "available",
            "capabilities": ["navigate", "carry", "deliver"],
            "payload_capacity_kg": 2.0,
        },
        projection_envelope=envelope,
    )
    drink = _entity(session, project, DRINK_NAME) or create_entity(
        session,
        project.id,
        "drink",
        DRINK_NAME,
        properties={"kind": "water", "container": "bottle", "sealed": True},
        projection_envelope=envelope,
    )
    destination = _entity(session, project, DESTINATION_NAME)
    if destination is None:
        raise ValueError(f"demo destination {DESTINATION_NAME!r} is unavailable")
    place_entity(
        session,
        model=model,
        entity=robot,
        x_m=-2.35,
        y_m=-1.45,
        z_m=0.19,
        observed_at=None,
        projection_envelope=envelope,
        dimensions_m=(0.48, 0.38, 0.38),
    )
    place_entity(
        session,
        model=model,
        entity=drink,
        x_m=0.2,
        y_m=-0.15,
        z_m=0.52,
        observed_at=None,
        projection_envelope=envelope,
        dimensions_m=(0.08, 0.08, 0.24),
    )
    create_relationship(
        session,
        project.id,
        robot.id,
        drink.id,
        "assigned_item",
        projection_envelope=envelope,
    )
    create_relationship(
        session,
        project.id,
        robot.id,
        destination.id,
        "delivery_destination",
        projection_envelope=envelope,
    )
    complete_projection_run(
        session,
        projection_run,
        metadata={"robot_entity_id": str(robot.id), "drink_entity_id": str(drink.id)},
    )

    operation_config = {
        "roles": [
            {"name": "carrier", "entity_refs": ["target"]},
            {"name": "payload", "entity_refs": ["linked:assigned_item"]},
            {
                "name": "dropoff",
                "entity_refs": ["linked:delivery_destination"],
            },
        ],
        "driver": "spatial_simulation",
        "site_model_id": str(model.id),
        "resource_role": "carrier",
        "item_role": "payload",
        "destination_role": "dropoff",
        "duration_seconds": 30,
        "samples_per_leg": 12,
        "carry_height_m": 0.33,
        "delivery_offset_m": [0.0, -0.65, 0.5],
        "target_executing_state": "delivering",
        "target_succeeded_state": "available",
        "target_failed_state": "failed",
        "target_cancelled_state": "cancelled",
    }
    operation = session.exec(
        select(OntologyOperationTypeDefinition)
        .where(OntologyOperationTypeDefinition.project_id == project.id)
        .where(OntologyOperationTypeDefinition.name == OPERATION_NAME)
        .where(OntologyOperationTypeDefinition.status == "active")
    ).first()
    if operation is None:
        operation = create_operation_type(
            session,
            project=project,
            name=OPERATION_NAME,
            display_name="Deliver assigned drink",
            description="Pick up the assigned drink and carry it to the configured destination.",
            target_entity_type="mobile_robot",
            allowed_source_states=["available"],
            approval_policy={"requires_approval": False, "allow_auto_execute": True},
            side_effect_kind="external",
            execution_adapter="resource_task",
            adapter_config=operation_config,
            actor_id=project.owner_id,
        )
    else:
        update_operation_type(
            session,
            operation_type=operation,
            project=project,
            display_name="Deliver assigned drink",
            description="Pick up the assigned drink and carry it to the configured destination.",
            adapter_config=operation_config,
        )
    session.commit()
    return {
        "model_id": model.id,
        "robot_id": robot.id,
        "drink_id": drink.id,
        "destination_id": destination.id,
        "operation_type_id": operation.id,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True)
    args = parser.parse_args()
    register_models()
    engine = create_ontology_cli_engine()
    with Session(engine) as session:
        project = session.get(Project, uuid.UUID(args.project_id))
        if project is None:
            raise SystemExit(f"project {args.project_id} not found")
        seeded = seed_delivery_scenario(session, project)
        print(
            f"seeded {ROBOT_NAME!r} with operation {seeded['operation_type_id']} "
            f"in model {seeded['model_id']}"
        )


if __name__ == "__main__":
    main()
