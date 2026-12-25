"""Shared freshness includes the branch-labelled rows Main adopted at merge."""

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections.signature import network_graph_signature
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.tests.support.main_membership import create_branch, join_main
from backend.tests.support.data_access import access_fixture as access_fixture


def test_main_source_digest_changes_when_an_adopted_entity_changes(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        project = session.get(Project, f.project)
        branch = create_branch(session, project, "Adopted")
        with selected_branch_scope(branch.id):
            entity = Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                project_branch_id=branch.id,
                entity_type="record",
                canonical_name="Input",
            )
            session.add(entity)
            session.flush()
        join_main(session, project, branch)
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        before = network_graph_signature(session, project_id=f.project, tenant_id=f.tenant)
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE entities SET canonical_name='Changed adopted record', "
                "updated_at=updated_at+interval '1 second' WHERE id=:id"
            ),
            {"id": entity.id},
        )
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert network_graph_signature(session, project_id=f.project, tenant_id=f.tenant) != before
