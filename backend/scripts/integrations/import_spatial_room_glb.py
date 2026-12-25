"""Import a phone-scanned GLB as a governed Lodge spatial room model."""

from __future__ import annotations

import argparse
import uuid
from pathlib import Path

from sqlmodel import Session, col, select

import backend.modules.ontology  # noqa: F401
from backend.core.files.persistence import create_file_asset
from backend.core.ontology.registry.core import create_entity
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.site_models import SiteModelVersion
from backend.models.projects.projects import Project
from backend.models.registry import register_models
from backend.modules.assets import AssetKind
from backend.modules.ontology.geo.site_models import execute_site_model_validation
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_MANUAL_ASSERTED,
    complete_projection_run,
    start_projection_run,
)
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine


def import_scan(
    session: Session,
    *,
    project: Project,
    source_path: Path,
    room_name: str,
) -> SiteModelVersion:
    payload = source_path.read_bytes()
    run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=uuid.uuid4(),
        trigger_kind="spatial_room_scan_import",
        projector_id="spatial_room_scan_import",
        write_scope=f"spatial_room_scan_import:{project.id}:{room_name}",
        actor_id=project.owner_id,
        confidence=1.0,
        review_status=REVIEW_STATUS_MANUAL_ASSERTED,
        metadata={"source_filename": source_path.name},
    )
    room = session.exec(
        select(Entity)
        .where(col(Entity.project_id) == project.id)
        .where(col(Entity.canonical_name) == room_name)
        .where(col(Entity.archived_at).is_(None))
    ).first()
    if room is None:
        room = create_entity(
            session,
            project.id,
            "room",
            room_name,
            properties={
                "capture_method": "phone_scan",
                "source_format": "glb",
                "source_filename": source_path.name,
                "coordinate_frame": "local_z_up_metres",
            },
            projection_envelope=envelope,
        )
    prior_versions = list(
        session.exec(
            select(SiteModelVersion)
            .where(col(SiteModelVersion.project_id) == project.id)
            .where(col(SiteModelVersion.facility_entity_id) == room.id)
        ).all()
    )
    version = max((item.version for item in prior_versions), default=0) + 1
    source = create_file_asset(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=project.owner_id,
        data=payload,
        filename=source_path.name,
        content_type="model/gltf-binary",
        name=f"{room_name} scan v{version}",
        metadata={"source": "phone_scan", "facility_entity_id": str(room.id)},
    )
    model = SiteModelVersion(
        tenant_id=project.tenant_id,
        project_id=project.id,
        facility_entity_id=room.id,
        source_file_id=source.id,
        created_by=project.owner_id,
        name=room_name,
        version=version,
        source_format="glb",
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
    complete_projection_run(
        session,
        run,
        metadata={"room_entity_id": str(room.id), "site_model_id": str(model.id)},
    )
    session.commit()
    return model


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--room-name", default="Scanned room")
    args = parser.parse_args()
    register_models()
    with Session(create_ontology_cli_engine()) as session:
        project = session.get(Project, uuid.UUID(args.project_id))
        if project is None:
            raise SystemExit(f"project {args.project_id} not found")
        model = import_scan(
            session,
            project=project,
            source_path=args.source,
            room_name=args.room_name,
        )
        print(f"imported {args.source.name!r} as {model.name!r} model {model.id}")


if __name__ == "__main__":
    main()
