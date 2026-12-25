"""Seed the ontology-native Hive box workcell for Spatial-view development."""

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

WORKCELL_NAME = "Hive box assembly cell"
MODEL_NAME = "Hive assembly workcell"

# Entity type, name, properties, position, dimensions, color, optional compound mesh.
WORKCELL_ENTITIES = (
    ("equipment", "Assembly table", {"role": "assembly_surface"}, (0.0, 0.0, 0.05),
     (0.9, 0.72, 0.1), "#29384a", None),
    ("hive_device", "Two-axis assembly cradle",
     {"capabilities": ["orient_workpiece"], "status": "online"}, (0.0, 0.0, 0.115),
     (0.42, 0.34, 0.03), "#2d91b8", None),
    ("hive_device", "Panel carousel",
     {"capabilities": ["present_part"], "status": "online"}, (-0.58, 0.0, 0.12),
     (0.3, 0.54, 0.04), "#495565", None),
    ("hive_device", "XYZ assembly gantry",
     {"capabilities": ["translate_tool"], "status": "online"}, (0.0, 0.0, 0.1),
     (1.2, 0.82, 0.68), "#64748b", (
         (-0.52, 0.0, 0.0, 0.055, 0.72, 0.62),
         (0.52, 0.0, 0.0, 0.055, 0.72, 0.62),
         (0.0, 0.0, 0.58, 1.1, 0.055, 0.055),
         (0.0, 0.0, 0.34, 0.055, 0.055, 0.48),
     )),
    ("hive_device", "Rotating press toolhead",
     {"capabilities": ["rotate_tool", "press_joint"], "status": "online"},
     (0.0, 0.0, 0.49), (0.09, 0.09, 0.12), "#ef6b3b", None),
    ("hive_sensor", "Overhead inspection camera",
     {"capabilities": ["estimate_part_pose", "verify_geometry"], "status": "online"},
     (0.32, -0.3, 0.72), (0.12, 0.1, 0.08), "#8b5cf6", None),
    ("hive_sensor", "Assembly load cell",
     {"capabilities": ["measure_joint_force"], "status": "online"},
     (0.0, 0.0, 0.092), (0.2, 0.16, 0.012), "#22c55e", None),
)

PARTS = (
    ("Base panel", (-0.58, -0.2, 0.165), (0.28, 0.22, 0.008)),
    ("Front panel", (-0.58, -0.12, 0.165), (0.28, 0.008, 0.16)),
    ("Right panel", (-0.58, -0.04, 0.165), (0.008, 0.22, 0.16)),
    ("Back panel", (-0.58, 0.04, 0.165), (0.28, 0.008, 0.16)),
    ("Left panel", (-0.58, 0.12, 0.165), (0.008, 0.22, 0.16)),
    ("Lid panel", (-0.58, 0.2, 0.165), (0.28, 0.22, 0.008)),
)


def _entity(session: Session, project: Project, entity_type: str, name: str,
            properties: dict, envelope) -> Entity:
    entity = session.exec(
        select(Entity).where(col(Entity.project_id) == project.id)
        .where(col(Entity.canonical_name) == name).where(col(Entity.archived_at).is_(None))
    ).first()
    return entity or create_entity(session, project.id, entity_type, name,
                                   properties=properties, projection_envelope=envelope)


def seed(session: Session, project: Project) -> SiteModelVersion:
    run, envelope = start_projection_run(
        session, tenant_id=project.tenant_id, project_id=project.id,
        source_asset_kind=AssetKind.ENTITY, source_asset_id=uuid.uuid4(),
        trigger_kind="hive_workcell_seed", projector_id="hive_workcell_seed",
        write_scope=f"hive_workcell_seed:{project.id}", actor_id=project.owner_id,
        confidence=1.0, review_status=REVIEW_STATUS_MANUAL_ASSERTED,
        metadata={"seed": WORKCELL_NAME},
    )
    workcell = _entity(
        session,
        project,
        "facility",
        WORKCELL_NAME,
        {"purpose": "multi-device autonomous assembly", "status": "online"},
        envelope,
    )
    model = session.exec(
        select(SiteModelVersion).where(col(SiteModelVersion.project_id) == project.id)
        .where(col(SiteModelVersion.facility_entity_id) == workcell.id)
        .where(col(SiteModelVersion.name) == MODEL_NAME)
    ).first()
    if model is None:
        source = create_file_asset(
            session, project_id=project.id, tenant_id=project.tenant_id,
            created_by=project.owner_id, data=_glb(boxes=[(0, 0, -0.02, 1.55, 1.1, 0.02)]),
            filename="hive-workcell.glb", content_type="model/gltf-binary", name=MODEL_NAME,
            metadata={"source": "hive_workcell_seed", "facility_entity_id": str(workcell.id)},
        )
        model = SiteModelVersion(
            tenant_id=project.tenant_id, project_id=project.id,
            facility_entity_id=workcell.id, source_file_id=source.id,
            created_by=project.owner_id, name=MODEL_NAME, version=1, source_format="glb",
            progress={"stage": "queued", "completed": 0, "total": 0},
        )
        session.add(model)
        session.commit()
        session.refresh(model)
        execute_site_model_validation(session, model_id=model.id)
        session.commit()
        session.refresh(model)
    if model.status != "ready":
        raise RuntimeError(model.error or f"model validation ended in {model.status}")

    placed: list[str] = []
    entries = list(WORKCELL_ENTITIES) + [
        ("material_component", name, {"material": "basswood", "state": "presented"},
         position, dimensions, "#c99758", None) for name, position, dimensions in PARTS
    ]
    for entity_type, name, properties, position, dimensions, _color, mesh in entries:
        if not isinstance(properties, dict):
            raise TypeError("workcell entity properties must be an object")
        entity = _entity(session, project, entity_type, name, properties, envelope)
        if mesh and session.exec(
            select(SiteModelEntityGeometry)
            .where(col(SiteModelEntityGeometry.site_model_id) == model.id)
            .where(col(SiteModelEntityGeometry.entity_id) == entity.id)
        ).first() is None:
            geometry_file = create_file_asset(
                session, project_id=project.id, tenant_id=project.tenant_id,
                created_by=project.owner_id, data=_glb(boxes=list(mesh)),
                filename=f"{name.lower().replace(' ', '-')}.glb",
                content_type="model/gltf-binary", name=f"{name} geometry",
                metadata={"source": "hive_workcell_seed", "entity_id": str(entity.id)},
            )
            bind_glb_geometry(session, model=model, entity=entity, source_file=geometry_file,
                              projection_envelope=envelope)
        create_relationship(session, project.id, entity.id, workcell.id, "located_in",
                            projection_envelope=envelope)
        place_entity(session, model=model, entity=entity, x_m=position[0], y_m=position[1],
                     z_m=position[2], observed_at=None, projection_envelope=envelope,
                     dimensions_m=dimensions)
        placed.append(str(entity.id))
    complete_projection_run(session, run, metadata={"site_model_id": str(model.id),
                                                     "entity_ids": placed})
    session.commit()
    return model


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True)
    args = parser.parse_args()
    register_models()
    with Session(create_ontology_cli_engine()) as session:
        project = session.get(Project, uuid.UUID(args.project_id))
        if project is None:
            raise SystemExit(f"project {args.project_id} not found")
        model = seed(session, project)
        entity_count = len(WORKCELL_ENTITIES) + len(PARTS)
        print(f"seeded {WORKCELL_NAME!r} as model {model.id} with {entity_count} entities")


if __name__ == "__main__":
    main()
