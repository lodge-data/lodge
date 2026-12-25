"""Import a GLB environment whose visible object roots are ontology entities."""

from __future__ import annotations

import argparse
import json
import uuid
from pathlib import Path

from sqlmodel import Session, col, func, select

import backend.modules.ontology  # noqa: F401
from backend.core.files.persistence import create_file_asset
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.site_models import SiteModelVersion
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.registry import register_models
from backend.modules.assets import AssetKind
from backend.modules.ontology.geo.site_models import (
    activate_site_model,
    execute_site_model_validation,
)
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_MANUAL_ASSERTED,
    complete_projection_run,
    start_projection_run,
)
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine
from integrations.isaac_sim.glb_entity_identity import (
    discover_entity_nodes,
    embed_entity_ids,
    read_glb_document,
)


def _existing_scene_entities(
    session: Session,
    *,
    project_id: uuid.UUID,
    branch_id: uuid.UUID,
    environment_key: str,
) -> dict[int, Entity]:
    rows = session.exec(
        select(Entity).where(
            col(Entity.project_id) == project_id,
            col(Entity.project_branch_id) == branch_id,
            col(Entity.archived_at).is_(None),
        )
    ).all()
    result = {}
    for row in rows:
        if row.properties.get("isaac_environment") != environment_key:
            continue
        node_index = row.properties.get("isaac_node_index")
        if isinstance(node_index, int):
            result[node_index] = row
    return result


def import_environment(
    session: Session,
    *,
    project: Project,
    branch: ProjectBranch,
    facility: Entity,
    source_path: Path,
    environment_key: str,
    model_name: str,
) -> SiteModelVersion:
    source_payload = source_path.read_bytes()
    document, _remainder = read_glb_document(source_payload)
    scene_nodes = discover_entity_nodes(document)
    run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=facility.id,
        trigger_kind="isaac_environment_import",
        projector_id="isaac_environment_import",
        write_scope=f"isaac_environment_import:{facility.id}:{environment_key}",
        actor_id=project.owner_id,
        confidence=1.0,
        review_status=REVIEW_STATUS_MANUAL_ASSERTED,
        metadata={"environment": environment_key, "source_filename": source_path.name},
    )
    existing = _existing_scene_entities(
        session,
        project_id=project.id,
        branch_id=branch.id,
        environment_key=environment_key,
    )
    entity_ids = {}
    for node in scene_nodes:
        entity = existing.get(node.node_index)
        if entity is None:
            entity = create_entity(
                session,
                project.id,
                "physical_asset",
                node.name,
                properties={
                    "geometry_source": "isaac_usd",
                    "isaac_environment": environment_key,
                    "isaac_node_index": node.node_index,
                    "mesh_count": node.mesh_count,
                },
                context="Physical object authored in the imported Isaac environment.",
                projection_envelope=envelope,
            )
            create_relationship(
                session,
                project.id,
                entity.id,
                facility.id,
                "located_in",
                projection_envelope=envelope,
            )
        entity_ids[node.node_index] = str(entity.id)

    payload = embed_entity_ids(source_payload, entity_ids)
    latest = session.exec(
        select(func.max(SiteModelVersion.version)).where(
            col(SiteModelVersion.project_id) == project.id,
            col(SiteModelVersion.facility_entity_id) == facility.id,
            col(SiteModelVersion.project_branch_id) == branch.id,
        )
    ).one()
    version = int(latest or 0) + 1
    source = create_file_asset(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=project.owner_id,
        data=payload,
        filename=source_path.name,
        content_type="model/gltf-binary",
        name=f"{model_name} v{version}",
        metadata={
            "source": "isaac_environment",
            "environment": environment_key,
            "facility_entity_id": str(facility.id),
        },
    )
    model = SiteModelVersion(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch.id,
        facility_entity_id=facility.id,
        source_file_id=source.id,
        created_by=project.owner_id,
        name=model_name,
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
    activate_site_model(session, model=model)
    complete_projection_run(
        session,
        run,
        metadata={"entity_count": len(entity_ids), "site_model_id": str(model.id)},
    )
    session.commit()
    session.refresh(model)
    return model


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, required=True)
    parser.add_argument("--project-branch-id", type=uuid.UUID, required=True)
    parser.add_argument("--facility-entity-id", type=uuid.UUID, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--environment-key", required=True)
    parser.add_argument("--name", required=True)
    args = parser.parse_args()
    register_models()
    with Session(create_ontology_cli_engine()) as session:
        project = session.get(Project, args.project_id)
        branch = session.get(ProjectBranch, args.project_branch_id)
        if project is None or branch is None or branch.project_id != args.project_id:
            raise SystemExit("project branch is unavailable")
        with selected_branch_scope(branch.id):
            facility = session.get(Entity, args.facility_entity_id)
            if facility is None or facility.project_id != project.id:
                raise SystemExit("facility entity is unavailable")
            model = import_environment(
                session,
                project=project,
                branch=branch,
                facility=facility,
                source_path=args.source,
                environment_key=args.environment_key,
                model_name=args.name,
            )
            print(json.dumps({"model_id": str(model.id), "status": model.status}, sort_keys=True))


if __name__ == "__main__":
    main()
