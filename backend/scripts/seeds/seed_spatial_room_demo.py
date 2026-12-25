"""Seed one local-coordinate apartment room for Spatial-view verification."""

from __future__ import annotations

import argparse
import uuid

from sqlmodel import Session, col, select

import backend.modules.ontology  # noqa: F401
from backend.core.files.persistence import create_file_asset
from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.site_models import SiteModelEntityGeometry, SiteModelVersion
from backend.models.projects.projects import Project
from backend.models.registry import register_models
from backend.modules.assets import AssetKind
from backend.modules.ontology.geo.site_models import execute_site_model_validation
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_MANUAL_ASSERTED,
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.spatial.geometry import bind_glb_geometry
from backend.modules.ontology.spatial.placements import place_entity
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine
from backend.scripts.seeds.seed_site_model_demo import _glb

ROOM_NAME = "Demo apartment living room"
MODEL_NAME = "Living room entity scene"

DEMO_ENTITIES = (
    (
        "furniture",
        "Living room sofa",
        {"kind": "sofa", "material": "fabric", "seats": 3},
        (-0.9, 1.35, 0.39),
        (2.4, 0.9, 0.78),
    ),
    (
        "furniture",
        "Coffee table",
        {"kind": "table", "material": "wood"},
        (0.2, -0.15, 0.21),
        (1.15, 0.7, 0.42),
    ),
    (
        "appliance",
        "Media console",
        {"kind": "media_console", "power_state": "standby"},
        (0.0, -2.05, 0.275),
        (2.1, 0.38, 0.55),
    ),
    (
        "hive_sensor",
        "Living room camera",
        {"device": "camera", "status": "online", "field_of_view_degrees": 86},
        (-2.8, -2.1, 2.25),
        (0.24, 0.18, 0.18),
    ),
)

DEMO_ENTITY_MESHES = {
    "Living room sofa": [
        (0.0, 0.0, -0.18, 2.4, 0.9, 0.42),
        (0.0, 0.36, 0.16, 2.4, 0.18, 0.7),
        (-1.11, 0.0, 0.05, 0.18, 0.9, 0.52),
        (1.11, 0.0, 0.05, 0.18, 0.9, 0.52),
    ],
    "Coffee table": [
        (0.0, 0.0, 0.16, 1.15, 0.7, 0.1),
        (-0.47, -0.25, -0.05, 0.08, 0.08, 0.32),
        (0.47, -0.25, -0.05, 0.08, 0.08, 0.32),
        (-0.47, 0.25, -0.05, 0.08, 0.08, 0.32),
        (0.47, 0.25, -0.05, 0.08, 0.08, 0.32),
    ],
    "Media console": [(0.0, 0.0, 0.0, 2.1, 0.38, 0.55)],
}


def _room(session: Session, project: Project) -> Entity:
    room = session.exec(
        select(Entity)
        .where(col(Entity.project_id) == project.id)
        .where(col(Entity.canonical_name) == ROOM_NAME)
        .where(col(Entity.archived_at).is_(None))
    ).first()
    if room is None:
        source_id = uuid.uuid4()
        run, envelope = start_projection_run(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.ENTITY,
            source_asset_id=source_id,
            trigger_kind="spatial_room_demo",
            projector_id="spatial_room_demo",
            write_scope=f"spatial_room_demo:{source_id}",
            actor_id=project.owner_id,
            confidence=1.0,
            review_status=REVIEW_STATUS_MANUAL_ASSERTED,
            metadata={"seed": ROOM_NAME},
        )
        room = create_entity(
            session,
            project.id,
            "room",
            ROOM_NAME,
            properties={"width_m": 6.4, "depth_m": 4.8, "height_m": 2.7},
            projection_envelope=envelope,
        )
        complete_projection_run(session, run, metadata={"entity_id": str(room.id)})
        session.commit()
        session.refresh(room)
    return room


def _model(session: Session, project: Project, room: Entity) -> SiteModelVersion:
    model = session.exec(
        select(SiteModelVersion)
        .where(col(SiteModelVersion.project_id) == project.id)
        .where(col(SiteModelVersion.facility_entity_id) == room.id)
        .where(col(SiteModelVersion.name) == MODEL_NAME)
    ).first()
    if model is not None:
        return model

    # The source model is only the room entity: floor, three walls, and a
    # doorway return. Furniture and sensors are separate entity geometries,
    # never anonymous triangles baked into the room asset.
    # This is deterministic verification geometry; production rooms arrive as
    # GLB scans or converted CAD/BIM assets through the normal upload route.
    payload = _glb(
        boxes=[
            (0.0, 0.0, -0.08, 6.4, 4.8, 0.08),
            (0.0, 2.36, 0.0, 6.4, 0.08, 2.7),
            (-3.16, 0.0, 0.0, 0.08, 4.8, 2.7),
            (3.16, 0.75, 0.0, 0.08, 3.3, 2.7),
            (3.16, -1.85, 0.0, 0.08, 1.1, 2.7),
        ]
    )
    source = create_file_asset(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=project.owner_id,
        data=payload,
        filename="living-room.glb",
        content_type="model/gltf-binary",
        name=MODEL_NAME,
        metadata={"source": "spatial_room_demo", "facility_entity_id": str(room.id)},
    )
    model = SiteModelVersion(
        tenant_id=project.tenant_id,
        project_id=project.id,
        facility_entity_id=room.id,
        source_file_id=source.id,
        created_by=project.owner_id,
        name=MODEL_NAME,
        version=2,
        source_format="glb",
        progress={"stage": "queued", "completed": 0, "total": 0},
    )
    session.add(model)
    session.commit()
    session.refresh(model)
    execute_site_model_validation(session, model_id=model.id)
    session.commit()
    session.refresh(model)
    return model


def _placed_entities(
    session: Session,
    project: Project,
    room: Entity,
    model: SiteModelVersion,
) -> None:
    run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.FILE,
        source_asset_id=model.source_file_id,
        trigger_kind="spatial_room_demo_entities",
        projector_id="spatial_room_demo_entities",
        write_scope=f"spatial_room_demo_entities:{model.id}",
        actor_id=project.owner_id,
        confidence=1.0,
        review_status=REVIEW_STATUS_MANUAL_ASSERTED,
        metadata={"site_model_id": str(model.id)},
    )
    placed: list[str] = []
    for entity_type, name, properties, position, dimensions in DEMO_ENTITIES:
        entity = session.exec(
            select(Entity)
            .where(col(Entity.project_id) == project.id)
            .where(col(Entity.canonical_name) == name)
            .where(col(Entity.archived_at).is_(None))
        ).first()
        if entity is None:
            entity = create_entity(
                session,
                project.id,
                entity_type,
                name,
                properties=properties,
                projection_envelope=envelope,
            )
        existing_geometry = session.exec(
            select(SiteModelEntityGeometry)
            .where(col(SiteModelEntityGeometry.site_model_id) == model.id)
            .where(col(SiteModelEntityGeometry.entity_id) == entity.id)
        ).first()
        mesh_boxes = DEMO_ENTITY_MESHES.get(name)
        if existing_geometry is None and mesh_boxes is not None:
            geometry_file = create_file_asset(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                created_by=project.owner_id,
                data=_glb(boxes=mesh_boxes),
                filename=f"{name.lower().replace(' ', '-')}.glb",
                content_type="model/gltf-binary",
                name=f"{name} geometry",
                metadata={"source": "spatial_room_demo_entity", "entity_id": str(entity.id)},
            )
            bind_glb_geometry(
                session,
                model=model,
                entity=entity,
                source_file=geometry_file,
                projection_envelope=envelope,
            )
        create_relationship(
            session,
            project.id,
            entity.id,
            room.id,
            "located_in",
            projection_envelope=envelope,
        )
        place_entity(
            session,
            model=model,
            entity=entity,
            x_m=position[0],
            y_m=position[1],
            z_m=position[2],
            observed_at=None,
            projection_envelope=envelope,
            dimensions_m=dimensions,
        )
        placed.append(str(entity.id))
    complete_projection_run(session, run, metadata={"entity_ids": placed})
    session.commit()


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
        room = _room(session, project)
        model = _model(session, project, room)
        if model.status != "ready":
            raise SystemExit(model.error or f"model validation ended in {model.status}")
        _placed_entities(session, project, room, model)
        print(f"seeded {ROOM_NAME!r} with model {model.id} and {len(DEMO_ENTITIES)} entities")


if __name__ == "__main__":
    main()
