from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlmodel import Session, col, select

from backend.core.files.persistence import create_file_asset
from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.ontology.registry.core import create_entity
from backend.core.spatial.reconstruction import create_reconstruction_revision
from backend.models.knowledge.site_models import SiteModelEntityGeometry
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.object_storage import get_object_storage
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)
from backend.scripts.seeds.seed_site_model_demo import _glb
from backend.tests.integration.network.test_spatial_placements import _ready_room_model


def test_reconstruction_revision_binds_entity_mesh_geometry(
    db_session: Session,
    project: Project,
) -> None:
    _room, source_model = _ready_room_model(db_session, project)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"mesh-reconstruction-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(source_model)

    with project_branch_scope(branch.id):
        source_id = uuid.uuid4()
        run, envelope = start_projection_run(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.ENTITY,
            source_asset_id=source_id,
            trigger_kind="test",
            projector_id="test_mesh_reconstruction",
            write_scope=f"test:{source_id}",
        )
        reconstructed = create_entity(
            db_session,
            project.id,
            "counter",
            "Traced counter",
            projection_envelope=envelope,
        )
        complete_projection_run(db_session, run)
        payload = _glb(boxes=[(0, 0, 0, 2.0, 0.8, 0.7)])
        geometry_file = create_file_asset(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            created_by=project.owner_id,
            data=payload,
            filename="traced-counter.glb",
            content_type="model/gltf-binary",
        )

        revision = create_reconstruction_revision(
            db_session,
            project_id=project.id,
            source=source_model,
            revision_name="Mesh reconstruction v1",
            specs=[
                {
                    "entity_id": str(reconstructed.id),
                    "name": reconstructed.canonical_name,
                    "position_m": [1.0, 2.0, 0.5],
                    "geometry_file_id": str(geometry_file.id),
                    "confidence": 0.9,
                    "evidence": "Traced from the validated source scan.",
                }
            ],
            actor_id=None,
            trigger_kind="test",
            projector_id="test_mesh_reconstruction",
        )

        geometry = db_session.exec(
            select(SiteModelEntityGeometry)
            .where(col(SiteModelEntityGeometry.site_model_id) == revision.id)
            .where(col(SiteModelEntityGeometry.entity_id) == reconstructed.id)
        ).one()
        assert geometry.geometry_kind == "glb"
        assert geometry.source_file_id == geometry_file.id
        assert geometry.source_content_hash == geometry_file.content_hash
        assert geometry.storage_path is not None
        assert (
            get_object_storage().get(f"site-models/{revision.id}/{geometry.storage_path}")
            == payload
        )
