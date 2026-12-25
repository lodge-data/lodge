"""Admin API coverage for projection-run purge operations."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.api.admin_ontology.projection_runs.purge import (
    purge_preview,
    purge_projection_scope,
)
from backend.api.admin_ontology.projection_runs.router import router as projection_runs_router
from backend.api.auth import get_current_user
from backend.api.deps import set_session_factory
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.projection.stamping import stamp_projection_run_counts
from backend.modules.ontology.tabular_mapping.projectors.entity import (
    tabular_entity_projector_id,
    tabular_entity_write_scope,
)
from backend.tests.api.tabular.projection_run_test_helpers import (
    seed_projection_run as _seed_projection_run,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def projection_client(session_factory, admin_user) -> Iterator[TestClient]:
    set_session_factory(session_factory)
    app = FastAPI()
    app.include_router(projection_runs_router, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: AuthUser(
        user_id=str(admin_user.id),
        email=admin_user.email,
        display_name=admin_user.display_name,
        is_admin=True,
        tenant_id=admin_user.tenant_id,
    )
    with TestClient(app) as client:
        yield client


def _property_provenance_count(session: Session, *, run_id: object) -> int:
    stmt = (
        select(func.count())
        .select_from(OntologyPropertyProvenance)
        .where(col(OntologyPropertyProvenance.projection_run_id) == run_id)
    )
    return int(session.scalar(stmt) or 0)


def test_projection_run_purge_preview_counts_default_scope(
    projection_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _table, run = _seed_projection_run(db_session, project)

    response = projection_client.post(f"/api/admin/ontology/projection-runs/{run.id}/purge-preview")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["run_id"] == str(run.id)
    assert body["project_id"] == str(project.id)
    assert body["projector_id"] == run.projector_id
    assert body["write_scope"] == run.write_scope
    assert body["counts"]["property_provenance"] == 1
    assert body["counts"]["relationship_contributions"] == 0
    assert body["counts"]["graph_fact_proposals_superseded"] == 0
    assert body["warnings"] == []


def test_tabular_entity_projection_refuses_incomplete_projection_scope_purge(
    projection_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _table, run = _seed_projection_run(db_session, project)
    mapping_id = uuid.uuid4()
    run.projector_id = tabular_entity_projector_id(mapping_id)
    run.write_scope = tabular_entity_write_scope(mapping_id, "game")
    db_session.add(run)
    db_session.commit()

    response = projection_client.post(f"/api/admin/ontology/projection-runs/{run.id}/purge-preview")

    assert response.status_code == 409
    assert "mapping-owned" in response.json()["detail"]


def test_projection_run_purge_requires_confirmed_scope_and_deletes_outputs(
    projection_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _table, run = _seed_projection_run(db_session, project)
    assert _property_provenance_count(db_session, run_id=run.id) == 1

    rejected = projection_client.post(
        f"/api/admin/ontology/projection-runs/{run.id}/purge",
        json={"confirm_write_scope": "wrong-scope"},
    )

    assert rejected.status_code == 422
    assert _property_provenance_count(db_session, run_id=run.id) == 1

    response = projection_client.post(
        f"/api/admin/ontology/projection-runs/{run.id}/purge",
        json={"confirm_write_scope": run.write_scope},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["purged"] is True
    assert body["run_id"] == str(run.id)
    assert body["project_id"] == str(project.id)
    assert body["projector_id"] == run.projector_id
    assert body["write_scope"] == run.write_scope
    assert body["counts"]["property_provenance"] == 1
    assert body["counts"]["relationship_contributions"] == 0
    assert body["counts"]["graph_fact_proposals_superseded"] == 0
    assert _property_provenance_count(db_session, run_id=run.id) == 0


def test_projection_run_purge_restamps_denormalized_counts(
    projection_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """The purge path re-stamps the run so the lean list never advertises the
    outputs it just removed."""
    _table, run = _seed_projection_run(db_session, project)
    stamp_projection_run_counts(db_session, run)
    db_session.commit()
    assert run.property_provenance_count == 1

    response = projection_client.post(
        f"/api/admin/ontology/projection-runs/{run.id}/purge",
        json={"confirm_write_scope": run.write_scope},
    )

    assert response.status_code == 200, response.text
    db_session.expire_all()
    refreshed = db_session.get(OntologyProjectionRun, run.id)
    assert refreshed is not None
    assert refreshed.property_provenance_count == 0
    # Entities are not part of the purge scope; the re-stamp keeps them.
    assert refreshed.entity_count == 1


def test_projection_run_purge_is_exactly_branch_scoped(
    db_session: Session,
    project: Project,
) -> None:
    table, main_run = _seed_projection_run(db_session, project)
    main_relationship = db_session.scalars(
        select(EntityRelationship).where(col(EntityRelationship.projection_run_id) == main_run.id)
    ).one()
    main_relationship.projector_id = main_run.projector_id
    main_relationship.write_scope = main_run.write_scope
    db_session.add(main_relationship)
    main_relationship_contribution = db_session.scalars(
        select(OntologyRelationshipContribution).where(
            col(OntologyRelationshipContribution.relationship_id) == main_relationship.id
        )
    ).one()
    main_relationship_contribution.projector_id = main_run.projector_id
    main_relationship_contribution.write_scope = main_run.write_scope
    db_session.add(main_relationship_contribution)

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Projection purge isolation",
        status="active",
    )
    db_session.add(branch)
    db_session.commit()
    branch_id = branch.id
    tenant_id = project.tenant_id
    project_id = project.id
    table_id = table.id
    main_run_id = main_run.id
    main_relationship_id = main_relationship.id
    source_asset_kind = main_run.source_asset_kind
    projector_id = main_run.projector_id
    write_scope = main_run.write_scope

    with selected_branch_scope(branch_id):
        branch_run = OntologyProjectionRun(
            tenant_id=tenant_id,
            project_id=project_id,
            project_branch_id=branch_id,
            source_asset_kind=source_asset_kind,
            source_asset_id=table_id,
            policy_id="legacy:manual",
            trigger_kind="manual",
            projector_id=projector_id,
            write_scope=write_scope,
            status="completed",
        )
        source = Entity(
            tenant_id=tenant_id,
            project_id=project_id,
            project_branch_id=branch_id,
            entity_type="account",
            canonical_name="Branch Acme",
        )
        target = Entity(
            tenant_id=tenant_id,
            project_id=project_id,
            project_branch_id=branch_id,
            entity_type="account",
            canonical_name="Branch Globex",
        )
        db_session.add(branch_run)
        db_session.add(source)
        db_session.add(target)
        db_session.flush()
        branch_relationship = EntityRelationship(
            tenant_id=tenant_id,
            project_id=project_id,
            project_branch_id=branch_id,
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type="knows",
            projection_run_id=branch_run.id,
            projector_id=branch_run.projector_id,
            write_scope=branch_run.write_scope,
        )
        branch_property = OntologyPropertyProvenance(
            tenant_id=tenant_id,
            project_id=project_id,
            project_branch_id=branch_id,
            entity_id=source.id,
            property_name="sector",
            value_fingerprint="branch-value",
            value_type="string",
            source_kind=source_asset_kind,
            source_id=table_id,
            projection_run_id=branch_run.id,
            projector_id=branch_run.projector_id,
            write_scope=branch_run.write_scope,
        )
        db_session.add(branch_relationship)
        db_session.add(branch_property)
        db_session.commit()
        branch_run_id = branch_run.id
        branch_relationship_id = branch_relationship.id
        branch_property_id = branch_property.id

    refreshed_main_run = db_session.get(OntologyProjectionRun, main_run_id)
    assert refreshed_main_run is not None
    main_preview = purge_preview(
        db_session,
        run=refreshed_main_run,
        projector_id=projector_id,
        write_scope=write_scope,
    )
    assert main_preview.counts.canonical_relationships == 1
    assert main_preview.counts.property_provenance == 1
    main_result = purge_projection_scope(
        db_session,
        run=refreshed_main_run,
        projector_id=projector_id,
        write_scope=write_scope,
        actor_id=None,
    )
    assert main_result.counts.canonical_relationships == 1
    assert main_result.counts.property_provenance == 1
    db_session.commit()
    assert db_session.get(EntityRelationship, main_relationship_id) is None
    assert _property_provenance_count(db_session, run_id=main_run_id) == 0

    with selected_branch_scope(branch_id):
        branch_run = db_session.get(OntologyProjectionRun, branch_run_id)
        assert branch_run is not None
        assert db_session.get(EntityRelationship, branch_relationship_id) is not None
        assert db_session.get(OntologyPropertyProvenance, branch_property_id) is not None
        preview = purge_preview(
            db_session,
            run=branch_run,
            projector_id=branch_run.projector_id,
            write_scope=branch_run.write_scope,
        )
        assert preview.counts.canonical_relationships == 1
        assert preview.counts.property_provenance == 1

        result = purge_projection_scope(
            db_session,
            run=branch_run,
            projector_id=branch_run.projector_id,
            write_scope=branch_run.write_scope,
            actor_id=None,
        )
        assert result.counts.canonical_relationships == 1
        assert result.counts.property_provenance == 1
        db_session.commit()

        assert db_session.get(EntityRelationship, branch_relationship_id) is None
        assert db_session.get(OntologyPropertyProvenance, branch_property_id) is None

    assert db_session.get(EntityRelationship, main_relationship_id) is None
