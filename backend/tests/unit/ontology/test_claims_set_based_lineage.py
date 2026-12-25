from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim, IdentityNamespace
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.claims import claims as claim_service
from backend.tests.unit.ontology.test_claims_set_based import (
    _completed_mapping_projection,
    _tabular_identity_mapping,
)


def test_selected_branch_uses_exact_projection_lineage_and_reports_main_orphan(
    db_session: Session,
    project: Project,
    caplog: pytest.LogCaptureFixture,
) -> None:
    mapping = _tabular_identity_mapping(
        db_session, project=project, entity_type="branch_game", column="gameid"
    )
    main_projection = _completed_mapping_projection(
        db_session, project=project, mapping=mapping
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"claim-lineage-{uuid.uuid4()}",
        clock_at=datetime.now(timezone.utc),
    )
    namespace = IdentityNamespace(
        tenant_id=project.tenant_id, name="gameid", display_name="Game ID"
    )
    materialized_at = datetime.now(timezone.utc)
    main_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="branch_game",
        canonical_name="Inherited main game",
        properties={
            "gameid": "MAIN-1",
            "_tabular": {"identity": {"gameid": "MAIN-1"}, "mapping_id": str(mapping.id)},
        },
        source_mapping_id=mapping.id,
        source_identity_key="main-1",
        projection_run_id=main_projection.id,
        created_at=materialized_at,
        updated_at=materialized_at,
    )
    db_session.add_all([branch, namespace, main_entity])
    db_session.commit()

    with selected_branch_scope(branch.id):
        branch_projection = _completed_mapping_projection(
            db_session, project=project, mapping=mapping, project_branch_id=branch.id
        )
        branch_projection_id = branch_projection.id
        branch_entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="branch_game",
            canonical_name="Branch game",
            properties={
                "gameid": "BRANCH-1",
                "_tabular": {
                    "identity": {"gameid": "BRANCH-1"},
                    "mapping_id": str(mapping.id),
                },
            },
            source_mapping_id=mapping.id,
            source_identity_key="branch-1",
            projection_run_id=branch_projection.id,
            created_at=materialized_at,
            updated_at=materialized_at,
        )
        db_session.add(branch_entity)
        db_session.commit()
        with caplog.at_level(logging.WARNING, logger=claim_service.__name__):
            assert claim_service.backfill_identifier_claims_for_project(
                db_session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="branch_game",
                configured_namespaces=("gameid",),
            ) == 2
        db_session.commit()
        claims = db_session.exec(
            select(EntityIdentifierClaim)
            .where(col(EntityIdentifierClaim.project_branch_id) == branch.id)
            .order_by(col(EntityIdentifierClaim.raw_value))
        ).all()

    branch_claim, main_claim = claims
    assert branch_claim.raw_value == "BRANCH-1"
    assert branch_claim.projection_run_id == branch_projection_id
    assert "orphaned_projection_run_id" not in branch_claim.metadata_json
    assert main_claim.raw_value == "MAIN-1"
    assert main_claim.projection_run_id is None
    assert main_claim.metadata_json["orphaned_projection_run_id"] == str(main_projection.id)
    assert "without 1 missing projection run" in caplog.text
